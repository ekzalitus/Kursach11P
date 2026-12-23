from datetime import timedelta

from django.contrib import messages
from django.contrib.auth import login
from django.contrib.auth.decorators import login_required
from django.contrib.auth.views import PasswordChangeView
from django.db.models import Avg, Count, Q
from django.shortcuts import redirect, render
from django.urls import reverse_lazy
from django.utils import timezone

from courses.models import Assignment, Course, Enrollment, Submission
from courses.selectors import courses_queryset, student_courses
from reports.services import teacher_stats

from .forms import ProfileForm, RegisterForm


def register(request):
    if request.user.is_authenticated:
        return redirect('accounts:cabinet')
    form = RegisterForm(request.POST or None)
    if request.method == 'POST' and form.is_valid():
        user = form.save()
        login(request, user)
        messages.success(request, 'Регистрация прошла успешно. Выберите курс в каталоге.')
        return redirect('courses:course_list')
    return render(request, 'accounts/register.html', {'form': form})


@login_required
def profile(request):
    form = ProfileForm(request.POST or None, request.FILES or None, instance=request.user)
    if request.method == 'POST' and form.is_valid():
        form.save()
        messages.success(request, 'Профиль сохранён.')
        return redirect('accounts:profile')
    return render(request, 'accounts/profile.html', {'form': form})


class PasswordChange(PasswordChangeView):
    template_name = 'courses/form.html'
    success_url = reverse_lazy('accounts:profile')
    extra_context = {'title': 'Смена пароля'}

    def form_valid(self, form):
        messages.success(self.request, 'Пароль изменён.')
        return super().form_valid(form)


@login_required
def cabinet(request):
    """Личный кабинет: содержимое зависит от роли."""
    user = request.user
    if user.is_manager:
        return _manager_cabinet(request)
    if user.is_teacher:
        return _teacher_cabinet(request)
    return _student_cabinet(request)


def _student_cabinet(request):
    user = request.user
    now = timezone.now()
    enrollments = student_courses(user).order_by('status', '-enrolled_at')
    active_courses = enrollments.filter(status=Enrollment.Status.ACTIVE).values('course')
    # задания активных курсов со сроком в ближайшие 14 дней, по которым ещё нет оценённого ответа
    deadlines = Assignment.objects.filter(
        lesson__course__in=active_courses, lesson__is_published=True,
        deadline__gte=now, deadline__lte=now + timedelta(days=14),
    ).exclude(pk__in=Submission.objects.filter(student=user, status__in=['submitted', 'graded'])
              .values('assignment')) \
        .select_related('lesson__course').order_by('deadline')
    stats = Submission.objects.filter(student=user).aggregate(
        total=Count('id'), graded=Count('id', filter=Q(status='graded')),
        avg=Avg('final_score', filter=Q(status='graded')), late=Count('id', filter=Q(is_late=True)))
    return render(request, 'accounts/cabinet_student.html', {
        'enrollments': enrollments, 'deadlines': deadlines, 'stats': stats,
        'returned': Submission.objects.filter(student=user, status='returned').select_related('assignment'),
        'notifications': user.notifications.filter(is_read=False)[:5],
    })


def _teacher_cabinet(request):
    user = request.user
    today = timezone.localdate()
    return render(request, 'accounts/cabinet_teacher.html', {
        'courses': courses_queryset().filter(teacher=user).order_by('status', 'title'),
        'pending': Submission.objects.filter(assignment__lesson__course__teacher=user, status='submitted')
                                     .select_related('student', 'assignment__lesson__course').order_by('submitted_at')[:15],
        'stats': teacher_stats(today - timedelta(days=90), today, teacher=user).first(),
        'notifications': user.notifications.filter(is_read=False)[:5],
    })


def _manager_cabinet(request):
    user = request.user
    return render(request, 'accounts/cabinet_manager.html', {
        'review': Course.objects.filter(status=Course.Status.REVIEW).select_related('teacher', 'category'),
        'counts': {
            'courses': Course.objects.filter(status=Course.Status.PUBLISHED).count(),
            'active': Enrollment.objects.filter(status=Enrollment.Status.ACTIVE).count(),
            'completed': Enrollment.objects.filter(status=Enrollment.Status.COMPLETED).count(),
            'pending': Submission.objects.filter(status='submitted').count(),
        },
        'notifications': user.notifications.filter(is_read=False)[:5],
    })
