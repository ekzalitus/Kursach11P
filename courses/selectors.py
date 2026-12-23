"""Запросы на чтение, используемые в нескольких представлениях."""
from django.db.models import Count, F, Q

from accounts.models import User

from .models import Assignment, Course, Enrollment, Submission

SORT_FIELDS = {
    'title': ['title'],
    '-rating': [F('rating').desc(nulls_last=True), 'title'],
    '-students': ['-students_count', 'title'],
    '-published': [F('published_at').desc(nulls_last=True)],
}


def courses_queryset():
    return Course.objects.select_related('category', 'teacher').with_stats()


def filter_courses(data, qs=None):
    """Каталог курсов: поиск и фильтрация по нескольким параметрам одновременно."""
    qs = qs if qs is not None else courses_queryset().published()
    q = (data.get('q') or '').strip()
    if q:
        qs = qs.filter(Q(title__icontains=q) | Q(description__icontains=q) | Q(teacher__last_name__icontains=q)
                       | Q(lessons__title__icontains=q)).distinct()
    if data.get('category'):
        qs = qs.filter(category=data['category'])
    if data.get('level'):
        qs = qs.filter(level=data['level'])
    if data.get('teacher'):
        qs = qs.filter(teacher=data['teacher'])
    if data.get('weeks_max'):
        qs = qs.filter(duration_weeks__lte=data['weeks_max'])
    if data.get('free_only'):
        qs = qs.annotate(active_now=Count('enrollments', filter=Q(enrollments__status=Enrollment.Status.ACTIVE),
                                          distinct=True)) \
            .filter(Q(max_students__isnull=True) | Q(max_students__gt=F('active_now')))
    return qs.order_by(*SORT_FIELDS.get(data.get('sort') or 'title'))


def unique_students_count():
    """Один студент на нескольких курсах учитывается один раз."""
    return Count('courses__enrollments__student', distinct=True,
                 filter=Q(courses__enrollments__status__in=Enrollment.COUNTED))


def teachers_queryset():
    return User.objects.filter(role=User.Role.TEACHER).annotate(
        courses_count=Count('courses', filter=Q(courses__status=Course.Status.PUBLISHED), distinct=True),
        students_count=unique_students_count(),
    )


def lessons_with_state(course, enrollment):
    """Уроки курса с отметками «пройден» и «доступен» для текущего студента."""
    from .services import lesson_available
    lessons = list(course.published_lessons().annotate(assignments_count=Count('assignments')))
    done = enrollment.completed_lesson_ids() if enrollment else set()
    for lesson in lessons:
        lesson.is_done = lesson.pk in done
        lesson.is_open = bool(enrollment) and lesson_available(enrollment, lesson)
    return lessons


def gradebook(course):
    """Ведомость курса: студенты × задания, в ячейке — последний ответ студента."""
    assignments = list(Assignment.objects.filter(lesson__course=course, lesson__is_published=True)
                       .select_related('lesson').order_by('lesson__order', 'pk'))
    enrollments = list(course.enrollments.filter(status__in=Enrollment.COUNTED).select_related('student')
                       .annotate(done=Count('progress', filter=Q(progress__lesson__is_published=True),
                                            distinct=True)).order_by('student__last_name'))
    subs = Submission.objects.filter(assignment__in=assignments).order_by('attempt')
    latest = {(s.student_id, s.assignment_id): s for s in subs}   # последняя попытка перезаписывает раннюю
    lessons_total = course.lessons.filter(is_published=True).count()
    rows = []
    for e in enrollments:
        cells = [latest.get((e.student_id, a.pk)) for a in assignments]
        rows.append({'enrollment': e, 'cells': cells,
                     'progress': e.progress_percent(done=e.done, total=lessons_total)})
    return assignments, rows


def pending_for_teacher(user):
    qs = Submission.objects.filter(status=Submission.Status.SUBMITTED)
    if not user.is_manager:
        qs = qs.filter(assignment__lesson__course__teacher=user)
    return qs


def student_courses(student):
    """Записи студента с процентом прогресса, вычисленным в запросе."""
    return student.enrollments.select_related('course', 'course__teacher').annotate(
        done=Count('progress', filter=Q(progress__lesson__is_published=True), distinct=True),
        total=Count('course__lessons', filter=Q(course__lessons__is_published=True), distinct=True),
    )

