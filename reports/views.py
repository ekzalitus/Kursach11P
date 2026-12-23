import csv
from datetime import timedelta

from django import forms
from django.http import HttpResponse
from django.shortcuts import render
from django.utils import timezone

from accounts.permissions import role_required

from . import services


class PeriodForm(forms.Form):
    date_from = forms.DateField(label='С', widget=forms.DateInput(attrs={'type': 'date'}, format='%Y-%m-%d'))
    date_to = forms.DateField(label='По', widget=forms.DateInput(attrs={'type': 'date'}, format='%Y-%m-%d'))

    def clean(self):
        cleaned = super().clean()
        d1, d2 = cleaned.get('date_from'), cleaned.get('date_to')
        if d1 and d2 and d2 < d1:
            raise forms.ValidationError('Конечная дата раньше начальной.')
        if d1 and d2 and (d2 - d1).days > 366:
            raise forms.ValidationError('Период не больше одного года.')
        return cleaned


def get_period(request):
    today = timezone.localdate()
    default = {'date_from': today - timedelta(days=90), 'date_to': today}
    bound = 'date_from' in request.GET or 'date_to' in request.GET
    form = PeriodForm(request.GET if bound else None, initial=default)
    if bound and form.is_valid():
        return form, form.cleaned_data['date_from'], form.cleaned_data['date_to']
    return form, default['date_from'], default['date_to']


@role_required('manager')
def dashboard(request):
    form, d1, d2 = get_period(request)
    return render(request, 'reports/dashboard.html', {
        'form': form, 'date_from': d1, 'date_to': d2,
        'courses': services.course_stats(d1, d2),
        'teachers': services.teacher_stats(d1, d2),
        'categories': services.category_stats(),
        'submissions': services.submission_stats(d1, d2),
        'months': services.enrollments_by_month(d1, d2),
        'grades': services.grade_distribution(),
        'top_students': services.top_students(),
    })


@role_required('manager')
def export_courses_csv(request):
    _, d1, d2 = get_period(request)
    response = HttpResponse(content_type='text/csv; charset=utf-8')
    response['Content-Disposition'] = f'attachment; filename="courses_{d1}_{d2}.csv"'
    response.write('﻿')
    writer = csv.writer(response, delimiter=';')
    writer.writerow(['Курс', 'Преподаватель', 'Записалось', 'Завершили', 'Покинули', 'Завершение, %',
                     'Средний итог, %', 'Рейтинг', 'Ответов на проверке'])
    for c in services.course_stats(d1, d2):
        writer.writerow([c.title, c.teacher.full_name, c.enrolled, c.completed, c.dropped,
                         f'{c.completion_rate:.1f}' if c.completion_rate is not None else '',
                         f'{c.avg_final:.1f}' if c.avg_final is not None else '',
                         f'{c.rating:.2f}' if c.rating is not None else '', c.pending])
    return response
