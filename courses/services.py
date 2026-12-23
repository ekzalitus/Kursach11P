"""Бизнес-логика платформы.

Все операции, меняющие состояние курсов, записей и ответов, собраны здесь. При нарушении правила
функции выбрасывают ValidationError с понятным сообщением, при нехватке прав — PermissionDenied.
"""
from decimal import ROUND_HALF_UP, Decimal

from django.core.exceptions import PermissionDenied, ValidationError
from django.db import IntegrityError, transaction
from django.db.models import Max, Sum
from django.utils import timezone

from .history import log_operation, notify, notify_managers, snapshot
from .models import (Assignment, Course, CourseReview, Enrollment, LessonProgress, OperationLog,
                     Submission)

Action = OperationLog.Action

PASS_THRESHOLDS = [(85, 5), (70, 4), (50, 3)]   # процент результата → оценка


def _change_status(obj, new_status, user, comment='', **fields):
    """Меняет статус, сохраняет дополнительные поля и пишет запись в журнал со снимком прежнего состояния."""
    before = snapshot(obj)
    old_display = obj.get_status_display()
    obj.status = new_status
    for name, value in fields.items():
        setattr(obj, name, value)
    obj.save()
    log_operation(obj, user, Action.STATUS, old_status=old_display, new_status=obj.get_status_display(),
                  comment=comment, before=before)
    return obj


def is_course_staff(user, course):
    """Преподаватель курса или администратор платформы."""
    return user.is_authenticated and (user.is_manager or course.teacher_id == user.pk)


def can_view_submission(user, submission):
    return user.pk == submission.student_id or is_course_staff(user, submission.assignment.lesson.course)


def grade_for(percent):
    for threshold, grade in PASS_THRESHOLDS:
        if percent >= threshold:
            return grade
    return 2


# ---------------------------------------------------------------------------
# Публикация курса
# ---------------------------------------------------------------------------

def submit_for_review(course, user):
    if course.teacher_id != user.pk:
        raise PermissionDenied
    if course.status != Course.Status.DRAFT:
        raise ValidationError('На проверку можно отправить только черновик.')
    lessons = course.lessons.filter(is_published=True)
    if not lessons.exists():
        raise ValidationError('В курсе нет ни одного опубликованного урока.')
    if not course.description.strip() or len(course.description) < 50:
        raise ValidationError('Опишите программу курса подробнее (не меньше 50 символов).')
    _change_status(course, Course.Status.REVIEW, user, 'Отправлен на проверку')
    notify_managers(f'Курс «{course}» ожидает проверки.', course.get_absolute_url())


def approve_course(course, manager):
    if not manager.is_manager:
        raise PermissionDenied
    if course.status != Course.Status.REVIEW:
        raise ValidationError('Курс не находится на проверке.')
    _change_status(course, Course.Status.PUBLISHED, manager, 'Курс одобрен', published_at=timezone.now(),
                   review_comment='')
    notify(course.teacher, f'Курс «{course}» опубликован.', course.get_absolute_url())


def reject_course(course, manager, comment):
    if not manager.is_manager:
        raise PermissionDenied
    if course.status != Course.Status.REVIEW:
        raise ValidationError('Курс не находится на проверке.')
    if not comment or len(comment.strip()) < 10:
        raise ValidationError('Опишите замечания (не меньше 10 символов).')
    _change_status(course, Course.Status.DRAFT, manager, 'Возвращён на доработку', review_comment=comment)
    notify(course.teacher, f'Курс «{course}» возвращён на доработку: {comment}', course.get_absolute_url())


def archive_course(course, user):
    if not is_course_staff(user, course):
        raise PermissionDenied
    if course.status != Course.Status.PUBLISHED:
        raise ValidationError('В архив переносится только опубликованный курс.')
    _change_status(course, Course.Status.ARCHIVED, user, 'Перенесён в архив')


# ---------------------------------------------------------------------------
# Запись на курс и прохождение уроков
# ---------------------------------------------------------------------------

def enroll(student, course):
    """Запись студента на опубликованный курс с проверкой числа мест."""
    if not student.is_student:
        raise ValidationError('Записываться на курсы могут только студенты.')
    with transaction.atomic():
        course = Course.objects.select_for_update().get(pk=course.pk)
        if course.status != Course.Status.PUBLISHED:
            raise ValidationError('Запись на этот курс закрыта.')
        existing = course.enrollments.filter(student=student, status__in=Enrollment.COUNTED).first()
        if existing:
            raise ValidationError('Вы уже записаны на этот курс.' if existing.status == Enrollment.Status.ACTIVE
                                  else 'Вы уже прошли этот курс.')
        if course.max_students is not None and course.active_students() >= course.max_students:
            raise ValidationError('На курсе нет свободных мест.')
        try:
            enrollment = Enrollment.objects.create(student=student, course=course)
        except IntegrityError:
            raise ValidationError('Вы уже записаны на этот курс.')
    log_operation(enrollment, student, Action.CREATE, new_status=enrollment.get_status_display())
    notify(course.teacher, f'На курс «{course}» записался {student}.', course.get_absolute_url())
    return enrollment


def drop_course(enrollment, user):
    if enrollment.student_id != user.pk and not user.is_manager:
        raise PermissionDenied
    if enrollment.status != Enrollment.Status.ACTIVE:
        raise ValidationError('Покинуть можно только курс, который вы проходите.')
    with transaction.atomic():
        # ответы на проверке больше не нужны преподавателю
        for sub in Submission.objects.filter(student=enrollment.student, status=Submission.Status.SUBMITTED,
                                             assignment__lesson__course=enrollment.course):
            _change_status(sub, Submission.Status.RETURNED, user, 'Студент покинул курс',
                           feedback='Студент покинул курс.')
        _change_status(enrollment, Enrollment.Status.DROPPED, user, 'Покинул курс')


def get_enrollment(student, course):
    return course.enrollments.filter(student=student, status__in=Enrollment.COUNTED).first()


def lesson_available(enrollment, lesson):
    """Урок доступен, если опубликован и (для последовательного курса) пройдены все предыдущие."""
    if not lesson.is_published:
        return False
    # Выпускникам доступна вся опубликованная программа для самостоятельного чтения.
    if enrollment.status == Enrollment.Status.COMPLETED or not enrollment.course.sequential:
        return True
    previous = enrollment.course.lessons.filter(is_published=True, order__lt=lesson.order)
    return not previous.exclude(progress__enrollment=enrollment).exists()


def complete_lesson(enrollment, lesson, user):
    if enrollment.student_id != user.pk:
        raise PermissionDenied
    if enrollment.status != Enrollment.Status.ACTIVE:
        raise ValidationError('Курс не проходится: вы завершили его или покинули.')
    if lesson.course_id != enrollment.course_id or not lesson_available(enrollment, lesson):
        raise ValidationError('Сначала пройдите предыдущие уроки.')
    _, created = LessonProgress.objects.get_or_create(enrollment=enrollment, lesson=lesson)
    if created:
        check_completion(enrollment)
    return created


# ---------------------------------------------------------------------------
# Задания и ответы
# ---------------------------------------------------------------------------

def submit_answer(student, assignment, text='', file=None):
    """Сдача ответа. Повторная сдача возможна только после возврата на доработку."""
    course = assignment.lesson.course
    enrollment = course.enrollments.filter(student=student, status=Enrollment.Status.ACTIVE).first()
    if enrollment is None:
        raise ValidationError('Сдавать задания могут только студенты, проходящие курс.')
    if not lesson_available(enrollment, assignment.lesson):
        raise ValidationError('Урок с этим заданием ещё не открыт.')
    if not (text or '').strip() and not file:
        raise ValidationError('Напишите ответ или приложите файл.')
    previous = Submission.objects.filter(assignment=assignment, student=student)
    if previous.filter(status=Submission.Status.SUBMITTED).exists():
        raise ValidationError('Предыдущий ответ ещё на проверке.')
    if previous.filter(status=Submission.Status.GRADED).exists():
        raise ValidationError('Задание уже оценено, повторная сдача невозможна.')
    is_late = assignment.is_overdue
    if is_late and not assignment.allow_late:
        raise ValidationError(f'Срок сдачи истёк {timezone.localtime(assignment.deadline):%d.%m.%Y %H:%M}.')
    attempt = (previous.aggregate(m=Max('attempt'))['m'] or 0) + 1
    try:
        with transaction.atomic():
            sub = Submission.objects.create(assignment=assignment, student=student, attempt=attempt,
                                            text=(text or '').strip(), file=file or '', is_late=is_late)
    except IntegrityError:
        raise ValidationError('Ответ уже отправлен.')
    log_operation(sub, student, Action.CREATE, new_status=sub.get_status_display(),
                  comment=f'Попытка {attempt}' + (', с опозданием' if is_late else ''))
    notify(course.teacher, f'Новый ответ: «{assignment}» от {student}.', sub.get_absolute_url())
    return sub


def apply_penalty(score, assignment, is_late):
    if not is_late or not assignment.late_penalty:
        return score
    factor = Decimal(100 - assignment.late_penalty) / Decimal(100)
    return (score * factor).quantize(Decimal('0.1'), rounding=ROUND_HALF_UP)


def grade_submission(submission, user, score, feedback=''):
    assignment = submission.assignment
    if not is_course_staff(user, assignment.lesson.course):
        raise PermissionDenied
    if submission.status != Submission.Status.SUBMITTED:
        raise ValidationError('Оценить можно только ответ, который ожидает проверки.')
    score = Decimal(str(score))
    if score < 0 or score > assignment.max_score:
        raise ValidationError(f'Балл должен быть от 0 до {assignment.max_score}.')
    final = apply_penalty(score, assignment, submission.is_late)
    with transaction.atomic():
        _change_status(submission, Submission.Status.GRADED, user,
                       f'Оценка {score}' + (f', со штрафом {final}' if final != score else ''),
                       score=score, final_score=final, feedback=feedback.strip(), graded_by=user,
                       graded_at=timezone.now())
    notify(submission.student, f'Задание «{assignment}» оценено: {final} из {assignment.max_score}.',
           submission.get_absolute_url())
    enrollment = assignment.lesson.course.enrollments.filter(student=submission.student,
                                                             status=Enrollment.Status.ACTIVE).first()
    if enrollment:
        check_completion(enrollment)
    return submission


def return_submission(submission, user, feedback):
    assignment = submission.assignment
    if not is_course_staff(user, assignment.lesson.course):
        raise PermissionDenied
    if submission.status != Submission.Status.SUBMITTED:
        raise ValidationError('Вернуть можно только ответ, который ожидает проверки.')
    if not feedback or len(feedback.strip()) < 10:
        raise ValidationError('Объясните, что нужно доработать (не меньше 10 символов).')
    _change_status(submission, Submission.Status.RETURNED, user, 'Возвращён на доработку',
                   feedback=feedback.strip(), graded_by=user, graded_at=timezone.now())
    notify(submission.student, f'Ответ на «{assignment}» возвращён на доработку.', submission.get_absolute_url())
    return submission


# ---------------------------------------------------------------------------
# Завершение курса и отзывы
# ---------------------------------------------------------------------------

def check_completion(enrollment):
    """Если пройдены все уроки и оценены все задания — курс завершён, считается итог."""
    if enrollment.status != Enrollment.Status.ACTIVE:
        return False
    course = enrollment.course
    lessons = course.lessons.filter(is_published=True)
    if lessons.exclude(progress__enrollment=enrollment).exists():
        return False
    assignments = Assignment.objects.filter(lesson__in=lessons)
    graded = Submission.objects.filter(assignment__in=assignments, student=enrollment.student,
                                       status=Submission.Status.GRADED)
    if graded.count() < assignments.count():
        return False
    final_score = grade = None
    if assignments.exists():
        got = graded.aggregate(s=Sum('final_score'))['s'] or Decimal(0)
        total = assignments.aggregate(s=Sum('max_score'))['s']
        final_score = (got * 100 / total).quantize(Decimal('0.1'), rounding=ROUND_HALF_UP)
        grade = grade_for(final_score)
    _change_status(enrollment, Enrollment.Status.COMPLETED, None, 'Курс пройден', completed_at=timezone.now(),
                   final_score=final_score, grade=grade)
    text = f'Поздравляем! Курс «{course}» пройден.'
    if final_score is not None:
        text += f' Результат {final_score}%, оценка {grade}.'
    notify(enrollment.student, text, enrollment.get_absolute_url())
    return True


def can_review(student, course):
    """Отзыв оставляет студент, который завершил курс или прошёл не меньше половины уроков."""
    enrollment = get_enrollment(student, course) if student.is_authenticated else None
    if enrollment is None:
        return False
    return enrollment.status == Enrollment.Status.COMPLETED or enrollment.progress_percent() >= 50


def leave_review(student, course, rating, text):
    if not can_review(student, course):
        raise ValidationError('Отзыв можно оставить после прохождения половины курса.')
    try:
        with transaction.atomic():
            return CourseReview.objects.create(student=student, course=course, rating=rating, text=text)
    except IntegrityError:
        raise ValidationError('Вы уже оставили отзыв об этом курсе.')
