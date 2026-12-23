from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied, ValidationError
from django.core.paginator import Paginator
from django.db import transaction
from django.db.models import Count, Q
from django.http import FileResponse, Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.utils.http import url_has_allowed_host_and_scheme
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_POST, require_safe

from accounts.forms import TeacherCreateForm
from accounts.models import User
from accounts.permissions import role_required

from . import services
from .forms import (AssignmentForm, CourseFilterForm, CourseForm, FeedbackForm, GradeForm, LessonForm,
                    LogFilterForm, MaterialForm, RejectForm, ReviewForm, SubmissionFilterForm, SubmissionForm)
from .history import history_for, log_operation, snapshot
from .models import (Assignment, Category, Course, Enrollment, Lesson, Material, Notification, OperationLog,
                     Submission)
from .selectors import (courses_queryset, filter_courses, gradebook, lessons_with_state, student_courses,
                        teachers_queryset)

Action = OperationLog.Action


# ---------------------------------------------------------------------------
# Вспомогательные функции
# ---------------------------------------------------------------------------

def paginate(request, queryset, per_page=10):
    return Paginator(queryset, per_page).get_page(request.GET.get('page'))


def redirect_back(request, default):
    nxt = request.POST.get('next') or request.GET.get('next')
    if nxt and url_has_allowed_host_and_scheme(nxt, {request.get_host()}, request.is_secure()):
        return redirect(nxt)
    return redirect(default)


def run_action(request, func, *args, success='', default='/'):
    """Выполняет бизнес-операцию и показывает результат или текст ошибки."""
    try:
        func(*args)
    except ValidationError as exc:
        for msg in exc.messages:
            messages.error(request, msg)
    else:
        if success:
            messages.success(request, success)
    return redirect_back(request, default)


def require_staff(user, course):
    if not services.is_course_staff(user, course):
        raise PermissionDenied


def _download(field):
    try:
        return FileResponse(field.open('rb'), as_attachment=True)
    except FileNotFoundError as exc:
        raise Http404('Файл не найден.') from exc


@login_required
@require_safe
@never_cache
def submission_file(request, filename):
    sub = get_object_or_404(Submission.objects.select_related('assignment__lesson__course'),
                            file=f'submissions/{filename}')
    if not services.can_view_submission(request.user, sub):
        raise PermissionDenied
    return _download(sub.file)


@login_required
@require_safe
@never_cache
def material_file(request, filename):
    material = get_object_or_404(Material.objects.select_related('lesson__course'), file=f'materials/{filename}')
    lesson = material.lesson
    if not services.is_course_staff(request.user, lesson.course):
        enrollment = services.get_enrollment(request.user, lesson.course)
        if not enrollment or not services.lesson_available(enrollment, lesson):
            raise PermissionDenied
    return _download(material.file)


def edit_object(request, form_class, title, success_url, instance=None, success_message='Сохранено.',
                **form_kwargs):
    """Общая обработка формы создания/изменения с записью в журнал."""
    form = form_class(request.POST or None, request.FILES or None, instance=instance, **form_kwargs)
    if request.method == 'POST' and form.is_valid():
        is_new = form.instance.pk is None
        before = None if is_new else snapshot(type(form.instance).objects.get(pk=form.instance.pk))
        obj = form.save()
        log_operation(obj, request.user, Action.CREATE if is_new else Action.UPDATE, before=before)
        messages.success(request, success_message)
        return redirect(success_url(obj) if callable(success_url) else success_url)
    return render(request, 'courses/form.html', {'form': form, 'title': title})


def confirm_delete(request, obj, success_url, can_delete=True, reason=''):
    if not can_delete:
        messages.error(request, reason)
        return redirect(request.META.get('HTTP_REFERER') or success_url)
    if request.method == 'POST':
        with transaction.atomic():
            log_operation(obj, request.user, Action.DELETE)
            obj.delete()
        messages.success(request, f'«{obj}» удалено.')
        return redirect(success_url)
    return render(request, 'courses/confirm_delete.html', {'object': obj})


# ---------------------------------------------------------------------------
# Главная, каталог, преподаватели
# ---------------------------------------------------------------------------

def home(request):
    published = courses_queryset().published()
    return render(request, 'courses/home.html', {
        'popular': published.order_by('-students_count', 'title')[:6],
        'new': published.order_by('-published_at')[:5],
        'categories': Category.objects.annotate(n=Count('courses', filter=Q(courses__status='published'))),
        'counts': {'courses': published.count(),
                   'teachers': User.objects.filter(role=User.Role.TEACHER).count(),
                   'students': User.objects.filter(role=User.Role.STUDENT).count()},
    })


def course_list(request):
    form = CourseFilterForm(request.GET or None)
    data = form.cleaned_data if form.is_valid() else {}
    return render(request, 'courses/course_list.html', {'form': form, 'page': paginate(request, filter_courses(data))})


def course_detail(request, pk):
    course = get_object_or_404(courses_queryset(), pk=pk)
    user = request.user
    is_staff = services.is_course_staff(user, course)
    # черновик и курс на проверке видят только преподаватель курса и администратор
    if course.status in (Course.Status.DRAFT, Course.Status.REVIEW) and not is_staff:
        raise PermissionDenied
    enrollment = services.get_enrollment(user, course) if user.is_authenticated else None
    ctx = {
        'course': course, 'is_staff': is_staff, 'enrollment': enrollment,
        'lessons': lessons_with_state(course, enrollment),
        'reviews': paginate(request, course.reviews.select_related('student'), 5),
        'places_left': course.places_left(),
    }
    if enrollment:
        ctx['progress'] = enrollment.progress_percent()
    if user.is_authenticated and user.is_student and services.can_review(user, course) \
            and not course.reviews.filter(student=user).exists():
        ctx['review_form'] = ReviewForm()
    if is_staff:
        ctx['all_lessons'] = course.lessons.annotate(n_assign=Count('assignments'))
        ctx['history'] = history_for(course)[:15]
        ctx['reject_form'] = RejectForm()
    return render(request, 'courses/course_detail.html', ctx)


def teacher_list(request):
    q = request.GET.get('q', '').strip()
    qs = teachers_queryset()
    if q:
        qs = qs.filter(Q(last_name__icontains=q) | Q(first_name__icontains=q) | Q(position__icontains=q))
    return render(request, 'courses/teacher_list.html', {'page': paginate(request, qs.order_by('last_name'), 15),
                                                          'q': q})


def teacher_detail(request, pk):
    teacher = get_object_or_404(teachers_queryset(), pk=pk)
    return render(request, 'courses/teacher_detail.html', {
        'teacher': teacher,
        'courses': courses_queryset().published().filter(teacher=teacher),
    })


@role_required('manager')
def teacher_create(request):
    return edit_object(request, TeacherCreateForm, 'Новый преподаватель', lambda u: u.get_absolute_url(),
                       success_message='Учётная запись преподавателя создана.')


# ---------------------------------------------------------------------------
# Курсы: создание, изменение, публикация
# ---------------------------------------------------------------------------

@role_required('teacher')
def course_create(request):
    return edit_object(request, CourseForm, 'Новый курс', lambda c: c.get_absolute_url(),
                       success_message='Курс создан как черновик. Добавьте уроки и отправьте его на проверку.',
                       teacher=request.user)


@login_required
def course_edit(request, pk):
    course = get_object_or_404(Course, pk=pk)
    require_staff(request.user, course)
    if course.status == Course.Status.REVIEW:
        messages.error(request, 'Курс на проверке — изменения будут доступны после решения администратора.')
        return redirect(course)
    return edit_object(request, CourseForm, f'Курс «{course}»', lambda c: c.get_absolute_url(), instance=course)


@login_required
def course_delete(request, pk):
    course = get_object_or_404(Course, pk=pk)
    require_staff(request.user, course)
    return confirm_delete(request, course, '/', can_delete=not course.enrollments.exists(),
                          reason='На курс уже записывались студенты — перенесите его в архив.')


@require_POST
@login_required
def course_submit(request, pk):
    course = get_object_or_404(Course, pk=pk)
    return run_action(request, services.submit_for_review, course, request.user,
                      success='Курс отправлен на проверку.', default=course.get_absolute_url())


@require_POST
@role_required('manager')
def course_approve(request, pk):
    course = get_object_or_404(Course, pk=pk)
    return run_action(request, services.approve_course, course, request.user,
                      success='Курс опубликован.', default=course.get_absolute_url())


@require_POST
@role_required('manager')
def course_reject(request, pk):
    course = get_object_or_404(Course, pk=pk)
    return run_action(request, services.reject_course, course, request.user, request.POST.get('comment', ''),
                      success='Курс возвращён преподавателю.', default=course.get_absolute_url())


@require_POST
@login_required
def course_archive(request, pk):
    course = get_object_or_404(Course, pk=pk)
    return run_action(request, services.archive_course, course, request.user,
                      success='Курс перенесён в архив.', default=course.get_absolute_url())


@login_required
def gradebook_view(request, pk):
    course = get_object_or_404(Course, pk=pk)
    require_staff(request.user, course)
    assignments, rows = gradebook(course)
    return render(request, 'courses/gradebook.html', {'course': course, 'assignments': assignments, 'rows': rows})


# ---------------------------------------------------------------------------
# Уроки, материалы, задания (преподаватель)
# ---------------------------------------------------------------------------

@login_required
def lesson_create(request, course_pk):
    course = get_object_or_404(Course, pk=course_pk)
    require_staff(request.user, course)
    return edit_object(request, LessonForm, f'Новый урок курса «{course}»', lambda l: l.get_absolute_url(),
                       course=course)


@login_required
def lesson_edit(request, pk):
    lesson = get_object_or_404(Lesson.objects.select_related('course'), pk=pk)
    require_staff(request.user, lesson.course)
    return edit_object(request, LessonForm, f'Урок «{lesson}»', lambda l: l.get_absolute_url(), instance=lesson)


@login_required
def lesson_delete(request, pk):
    lesson = get_object_or_404(Lesson.objects.select_related('course'), pk=pk)
    require_staff(request.user, lesson.course)
    used = lesson.progress.exists() or Submission.objects.filter(assignment__lesson=lesson).exists()
    return confirm_delete(request, lesson, lesson.course.get_absolute_url(), can_delete=not used,
                          reason='Урок уже проходили студенты — снять с публикации можно, удалить нельзя.')


@login_required
def material_create(request, lesson_pk):
    lesson = get_object_or_404(Lesson.objects.select_related('course'), pk=lesson_pk)
    require_staff(request.user, lesson.course)
    return edit_object(request, MaterialForm, f'Материал к уроку «{lesson}»', lesson.get_absolute_url(),
                       lesson=lesson)


@login_required
def material_delete(request, pk):
    material = get_object_or_404(Material.objects.select_related('lesson__course'), pk=pk)
    require_staff(request.user, material.lesson.course)
    return confirm_delete(request, material, material.lesson.get_absolute_url())


@login_required
def assignment_create(request, lesson_pk):
    lesson = get_object_or_404(Lesson.objects.select_related('course'), pk=lesson_pk)
    require_staff(request.user, lesson.course)
    return edit_object(request, AssignmentForm, f'Задание к уроку «{lesson}»', lambda a: a.get_absolute_url(),
                       lesson=lesson)


@login_required
def assignment_edit(request, pk):
    assignment = get_object_or_404(Assignment.objects.select_related('lesson__course'), pk=pk)
    require_staff(request.user, assignment.lesson.course)
    return edit_object(request, AssignmentForm, f'Задание «{assignment}»', lambda a: a.get_absolute_url(),
                       instance=assignment)


@login_required
def assignment_delete(request, pk):
    assignment = get_object_or_404(Assignment.objects.select_related('lesson__course'), pk=pk)
    require_staff(request.user, assignment.lesson.course)
    return confirm_delete(request, assignment, assignment.lesson.get_absolute_url(),
                          can_delete=not assignment.submissions.exists(),
                          reason='На задание уже есть ответы студентов — удалить его нельзя.')


# ---------------------------------------------------------------------------
# Обучение студента
# ---------------------------------------------------------------------------

@require_POST
@role_required('student')
def course_enroll(request, pk):
    course = get_object_or_404(Course, pk=pk)
    return run_action(request, services.enroll, request.user, course,
                      success='Вы записаны на курс. Начните с первого урока.', default=course.get_absolute_url())


@require_POST
@login_required
def enrollment_drop(request, pk):
    enrollment = get_object_or_404(Enrollment, pk=pk)
    return run_action(request, services.drop_course, enrollment, request.user,
                      success='Вы покинули курс.', default=enrollment.course.get_absolute_url())


@login_required
def enrollment_detail(request, pk):
    enrollment = get_object_or_404(Enrollment.objects.select_related('student', 'course'), pk=pk)
    if not (enrollment.student_id == request.user.pk or services.is_course_staff(request.user, enrollment.course)):
        raise PermissionDenied
    subs = Submission.objects.filter(student=enrollment.student, assignment__lesson__course=enrollment.course) \
        .select_related('assignment__lesson').order_by('assignment__lesson__order', 'assignment_id', 'attempt')
    return render(request, 'courses/enrollment_detail.html', {
        'e': enrollment, 'progress': enrollment.progress_percent(), 'submissions': subs,
        'lessons': lessons_with_state(enrollment.course, enrollment),
        'history': history_for(enrollment),
    })


@login_required
def lesson_detail(request, pk):
    lesson = get_object_or_404(Lesson.objects.select_related('course'), pk=pk)
    course = lesson.course
    user = request.user
    is_staff = services.is_course_staff(user, course)
    enrollment = services.get_enrollment(user, course)
    if not is_staff:
        if enrollment is None:
            messages.error(request, 'Запишитесь на курс, чтобы открыть уроки.')
            return redirect(course)
        if not services.lesson_available(enrollment, lesson):
            messages.error(request, 'Этот урок откроется после прохождения предыдущих.')
            return redirect(course)
    assignments = list(lesson.assignments.all())
    if enrollment:
        last = {}
        for s in Submission.objects.filter(student=user, assignment__in=assignments).order_by('attempt'):
            last[s.assignment_id] = s
        for a in assignments:
            a.my_last = last.get(a.pk)
    lessons = list(course.published_lessons())
    idx = next((i for i, l in enumerate(lessons) if l.pk == lesson.pk), None)
    return render(request, 'courses/lesson_detail.html', {
        'lesson': lesson, 'course': course, 'is_staff': is_staff, 'enrollment': enrollment,
        'materials': lesson.materials.all(), 'assignments': assignments,
        'is_done': enrollment is not None and lesson.progress.filter(enrollment=enrollment).exists(),
        'prev': lessons[idx - 1] if idx else None,
        'next': lessons[idx + 1] if idx is not None and idx + 1 < len(lessons) else None,
    })


@require_POST
@login_required
def lesson_complete(request, pk):
    lesson = get_object_or_404(Lesson.objects.select_related('course'), pk=pk)
    enrollment = services.get_enrollment(request.user, lesson.course)
    if enrollment is None:
        raise PermissionDenied
    return run_action(request, services.complete_lesson, enrollment, lesson, request.user,
                      success='Урок отмечен как пройденный.', default=lesson.get_absolute_url())


@login_required
def assignment_detail(request, pk):
    assignment = get_object_or_404(Assignment.objects.select_related('lesson__course'), pk=pk)
    course = assignment.lesson.course
    user = request.user
    is_staff = services.is_course_staff(user, course)
    enrollment = services.get_enrollment(user, course)
    if not is_staff and (enrollment is None or not services.lesson_available(enrollment, assignment.lesson)):
        raise PermissionDenied
    ctx = {'a': assignment, 'course': course, 'is_staff': is_staff, 'enrollment': enrollment}
    if enrollment:
        mine = assignment.submissions.filter(student=user).order_by('-attempt')
        ctx['mine'] = mine
        last = mine.first()
        ctx['can_submit'] = enrollment.status == Enrollment.Status.ACTIVE and \
            (last is None or last.status == Submission.Status.RETURNED)
        ctx['form'] = SubmissionForm()
    if is_staff:
        ctx['submissions'] = assignment.submissions.select_related('student').order_by('status', '-submitted_at')
    return render(request, 'courses/assignment_detail.html', ctx)


@require_POST
@login_required
def assignment_submit(request, pk):
    assignment = get_object_or_404(Assignment.objects.select_related('lesson__course'), pk=pk)
    form = SubmissionForm(request.POST, request.FILES)
    if not form.is_valid():
        for errors in form.errors.values():
            for e in errors:
                messages.error(request, e)
        return redirect(assignment)
    return run_action(request, services.submit_answer, request.user, assignment, form.cleaned_data['text'],
                      form.cleaned_data.get('file'), success='Ответ отправлен на проверку.',
                      default=assignment.get_absolute_url())


@require_POST
@role_required('student')
def review_add(request, pk):
    course = get_object_or_404(Course, pk=pk)
    form = ReviewForm(request.POST)
    if not form.is_valid():
        for errors in form.errors.values():
            for e in errors:
                messages.error(request, e)
        return redirect(course)
    return run_action(request, services.leave_review, request.user, course, form.cleaned_data['rating'],
                      form.cleaned_data['text'], success='Спасибо за отзыв!', default=course.get_absolute_url())


# ---------------------------------------------------------------------------
# Проверка ответов
# ---------------------------------------------------------------------------

@role_required('teacher', 'manager')
def submission_list(request):
    courses = Course.objects.all() if request.user.is_manager else request.user.courses.all()
    form = SubmissionFilterForm(request.GET or None, courses=courses)
    qs = Submission.objects.select_related('student', 'assignment__lesson__course').filter(
        assignment__lesson__course__in=courses)
    if form.is_valid():
        d = form.cleaned_data
        if d['course']:
            qs = qs.filter(assignment__lesson__course=d['course'])
        if d['status']:
            qs = qs.filter(status=d['status'])
        if d['late']:
            qs = qs.filter(is_late=True)
        if d['q']:
            qs = qs.filter(Q(student__last_name__icontains=d['q']) | Q(student__first_name__icontains=d['q']))
    else:
        qs = qs.filter(status=Submission.Status.SUBMITTED)
    return render(request, 'courses/submission_list.html', {
        'form': form, 'page': paginate(request, qs.order_by('status', 'submitted_at'), 15)})


@login_required
def submission_detail(request, pk):
    sub = get_object_or_404(Submission.objects.select_related('student', 'assignment__lesson__course',
                                                              'graded_by'), pk=pk)
    course = sub.assignment.lesson.course
    is_staff = services.is_course_staff(request.user, course)
    if not services.can_view_submission(request.user, sub):
        raise PermissionDenied
    ctx = {'s': sub, 'a': sub.assignment, 'course': course, 'is_staff': is_staff,
           'history': history_for(sub),
           'attempts': Submission.objects.filter(student=sub.student, assignment=sub.assignment).order_by('attempt')}
    if is_staff and sub.status == Submission.Status.SUBMITTED:
        ctx['grade_form'] = GradeForm(max_score=sub.assignment.max_score)
        ctx['return_form'] = FeedbackForm()
    return render(request, 'courses/submission_detail.html', ctx)


@require_POST
@login_required
def submission_grade(request, pk):
    sub = get_object_or_404(Submission.objects.select_related('assignment__lesson__course'), pk=pk)
    form = GradeForm(request.POST, max_score=sub.assignment.max_score)
    if not form.is_valid():
        for errors in form.errors.values():
            for e in errors:
                messages.error(request, e)
        return redirect(sub)
    return run_action(request, services.grade_submission, sub, request.user, form.cleaned_data['score'],
                      form.cleaned_data['feedback'], success='Ответ оценён.', default=sub.get_absolute_url())


@require_POST
@login_required
def submission_return(request, pk):
    sub = get_object_or_404(Submission.objects.select_related('assignment__lesson__course'), pk=pk)
    return run_action(request, services.return_submission, sub, request.user, request.POST.get('feedback', ''),
                      success='Ответ возвращён на доработку.', default=sub.get_absolute_url())


# ---------------------------------------------------------------------------
# Студенты, журнал, уведомления (администратор платформы)
# ---------------------------------------------------------------------------

@role_required('manager')
def student_list(request):
    q = request.GET.get('q', '').strip()
    qs = User.objects.filter(role=User.Role.STUDENT).annotate(
        active=Count('enrollments', filter=Q(enrollments__status=Enrollment.Status.ACTIVE), distinct=True),
        completed=Count('enrollments', filter=Q(enrollments__status=Enrollment.Status.COMPLETED), distinct=True),
    )
    if q:
        qs = qs.filter(Q(last_name__icontains=q) | Q(first_name__icontains=q) | Q(username__icontains=q)
                       | Q(email__icontains=q))
    return render(request, 'courses/student_list.html', {'page': paginate(request, qs.order_by('last_name'), 20),
                                                          'q': q})


@role_required('manager')
def student_detail(request, pk):
    student = get_object_or_404(User, pk=pk, role=User.Role.STUDENT)
    return render(request, 'courses/student_detail.html', {'student': student,
                                                            'enrollments': student_courses(student)})


@role_required('manager')
def log_list(request):
    form = LogFilterForm(request.GET or None)
    qs = OperationLog.objects.select_related('user', 'content_type')
    if form.is_valid():
        d = form.cleaned_data
        if d['model']:
            qs = qs.filter(content_type__model=d['model'])
        if d['action']:
            qs = qs.filter(action=d['action'])
        if d['user']:
            qs = qs.filter(Q(user__username__icontains=d['user']) | Q(user__last_name__icontains=d['user']))
    return render(request, 'courses/log_list.html', {'form': form, 'page': paginate(request, qs, 25)})


@role_required('manager')
def log_detail(request, pk):
    entry = get_object_or_404(OperationLog.objects.select_related('user', 'content_type'), pk=pk)
    obj = entry.obj
    return render(request, 'courses/log_detail.html', {
        'entry': entry, 'obj': obj,
        'timeline': OperationLog.objects.filter(content_type=entry.content_type, object_id=entry.object_id)
                                        .select_related('user'),
        'obj_url': obj.get_absolute_url() if obj is not None and hasattr(obj, 'get_absolute_url') else '',
    })


@login_required
def notification_list(request):
    if request.method == 'POST':
        request.user.notifications.filter(is_read=False).update(is_read=True)
        return redirect('courses:notifications')
    return render(request, 'courses/notifications.html', {
        'page': paginate(request, request.user.notifications.all(), 20)})


@login_required
def notification_open(request, pk):
    n = get_object_or_404(Notification, pk=pk, user=request.user)
    n.is_read = True
    n.save(update_fields=['is_read'])
    if n.url and url_has_allowed_host_and_scheme(n.url, {request.get_host()}):
        return redirect(n.url)
    return redirect('courses:notifications')

