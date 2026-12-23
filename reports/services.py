"""Статистика и отчёты платформы. Расчёты выполняются средствами ORM (annotate/aggregate/F/Q/Subquery)."""
from django.db.models import (Avg, Count, DurationField, ExpressionWrapper, F, FloatField, IntegerField, OuterRef,
                              Q, Subquery, Value)
from django.db.models.functions import Coalesce, NullIf, TruncMonth

from accounts.models import User
from courses.models import Category, Course, CourseReview, Enrollment, Submission
from courses.selectors import unique_students_count


# балл ответа в процентах от максимума задания (Decimal * float требует явного типа результата)
PERCENT = ExpressionWrapper(F('final_score') * 100.0 / F('assignment__max_score'), output_field=FloatField())


def _count_subquery(qs, field):
    """Подзапрос COUNT для подстановки в annotate без умножения строк соединениями."""
    return Coalesce(Subquery(qs.values(field).annotate(c=Count('pk')).values('c'), output_field=IntegerField()),
                    Value(0))


def course_stats(date_from, date_to):
    """По каждому опубликованному курсу: записи за период, завершившие, % завершения, средний итог, рейтинг."""
    period = Q(enrollments__enrolled_at__date__gte=date_from, enrollments__enrolled_at__date__lte=date_to)
    rating = CourseReview.objects.filter(course=OuterRef('pk')).values('course').annotate(a=Avg('rating')).values('a')
    pending = Submission.objects.filter(assignment__lesson__course=OuterRef('pk'), status='submitted')
    return Course.objects.exclude(status=Course.Status.DRAFT).select_related('teacher').annotate(
        enrolled=Count('enrollments', filter=period, distinct=True),
        completed=Count('enrollments', filter=period & Q(enrollments__status=Enrollment.Status.COMPLETED),
                        distinct=True),
        dropped=Count('enrollments', filter=period & Q(enrollments__status=Enrollment.Status.DROPPED),
                      distinct=True),
        avg_final=Avg('enrollments__final_score', filter=period),
        rating=Subquery(rating),
        pending=_count_subquery(pending, 'assignment__lesson__course'),
    ).annotate(
        completion_rate=ExpressionWrapper(F('completed') * 100.0 / NullIf(F('enrolled'), 0), output_field=FloatField()),
    ).order_by('-enrolled', 'title')


def teacher_stats(date_from, date_to, teacher=None):
    """Нагрузка преподавателей: курсы, студенты, проверенные ответы, средняя оценка и время проверки."""
    graded = Submission.objects.filter(graded_by=OuterRef('pk'), status='graded',
                                       graded_at__date__gte=date_from, graded_at__date__lte=date_to)
    pending = Submission.objects.filter(assignment__lesson__course__teacher=OuterRef('pk'), status='submitted')
    check_time = graded.annotate(
        d=ExpressionWrapper(F('graded_at') - F('submitted_at'), output_field=DurationField())
    ).values('graded_by').annotate(avg=Avg('d')).values('avg')
    avg_score = graded.values('graded_by').annotate(
        a=Avg(PERCENT)).values('a')
    rating = CourseReview.objects.filter(course__teacher=OuterRef('pk')).values('course__teacher') \
        .annotate(a=Avg('rating')).values('a')
    qs = User.objects.filter(role=User.Role.TEACHER).annotate(
        courses_count=Count('courses', filter=Q(courses__status=Course.Status.PUBLISHED), distinct=True),
        students=unique_students_count(),
        graded_count=_count_subquery(graded, 'graded_by'),
        pending_count=_count_subquery(pending, 'assignment__lesson__course__teacher'),
        avg_check=Subquery(check_time, output_field=DurationField()),
        avg_score=Subquery(avg_score, output_field=FloatField()),
        rating=Subquery(rating, output_field=FloatField()),
    ).order_by('-students', 'last_name')
    if teacher is not None:
        qs = qs.filter(pk=teacher.pk)
    return qs


def category_stats():
    return Category.objects.annotate(
        courses_count=Count('courses', filter=Q(courses__status=Course.Status.PUBLISHED), distinct=True),
        students_count=unique_students_count(),
    ).order_by('-students_count', 'name')


def submission_stats(date_from, date_to):
    qs = Submission.objects.filter(submitted_at__date__gte=date_from, submitted_at__date__lte=date_to)
    totals = qs.aggregate(
        total=Count('id'),
        graded=Count('id', filter=Q(status='graded')),
        returned=Count('id', filter=Q(status='returned')),
        pending=Count('id', filter=Q(status='submitted')),
        late=Count('id', filter=Q(is_late=True)),
        retries=Count('id', filter=Q(attempt__gt=1)),
        avg_percent=Avg(PERCENT, filter=Q(status='graded')),
    )
    return totals


def enrollments_by_month(date_from, date_to):
    return list(Enrollment.objects.filter(enrolled_at__date__gte=date_from, enrolled_at__date__lte=date_to)
                .annotate(month=TruncMonth('enrolled_at')).values('month')
                .annotate(total=Count('id'), completed=Count('id', filter=Q(status='completed')))
                .order_by('month'))


def grade_distribution():
    labels = {5: 'отлично', 4: 'хорошо', 3: 'удовлетворительно', 2: 'неудовлетворительно'}
    rows = Enrollment.objects.filter(status=Enrollment.Status.COMPLETED, grade__isnull=False) \
        .values('grade').annotate(n=Count('id')).order_by('-grade')
    return [{'grade': r['grade'], 'label': labels[r['grade']], 'n': r['n']} for r in rows]


def top_students(limit=10):
    return User.objects.filter(role=User.Role.STUDENT).annotate(
        completed=Count('enrollments', filter=Q(enrollments__status=Enrollment.Status.COMPLETED)),
        avg_final=Avg('enrollments__final_score', filter=Q(enrollments__status=Enrollment.Status.COMPLETED)),
    ).filter(completed__gt=0).order_by(F('avg_final').desc(nulls_last=True), '-completed')[:limit]
