from django import forms
from django.core.validators import MaxValueValidator
from django.db.models import Max
from django.utils import timezone

from accounts.models import User

from .models import (Assignment, Category, Course, CourseReview, Enrollment, Lesson, Material,
                     OperationLog, Submission)


class DateTimeInput(forms.DateTimeInput):
    input_type = 'datetime-local'

    def __init__(self, **kwargs):
        super().__init__(format='%Y-%m-%dT%H:%M', **kwargs)


# ---------------------------------------------------------------------------
# Формы преподавателя
# ---------------------------------------------------------------------------

class CourseForm(forms.ModelForm):
    class Meta:
        model = Course
        fields = ['title', 'category', 'level', 'duration_weeks', 'max_students', 'sequential', 'description',
                  'image']
        widgets = {'description': forms.Textarea(attrs={'rows': 8})}

    def __init__(self, *args, teacher=None, **kwargs):
        super().__init__(*args, **kwargs)
        # преподаватель нужен до проверки уникальности (teacher, title)
        if teacher is not None and not self.instance.pk:
            self.instance.teacher = teacher

    def clean_title(self):
        title = ' '.join(self.cleaned_data['title'].split())
        # поле teacher не входит в форму, поэтому Django не проверит ограничение (teacher, title) сам
        teacher_id = self.instance.teacher_id
        if teacher_id and Course.objects.filter(teacher_id=teacher_id, title__iexact=title) \
                .exclude(pk=self.instance.pk).exists():
            raise forms.ValidationError('У вас уже есть курс с таким названием.')
        return title

    def clean_max_students(self):
        value = self.cleaned_data.get('max_students')
        if value is not None and self.instance.pk:
            active = self.instance.enrollments.filter(status=Enrollment.Status.ACTIVE).count()
            if value < active:
                raise forms.ValidationError(f'На курсе уже обучается {active} чел.')
        return value

    def clean_description(self):
        text = self.cleaned_data['description'].strip()
        if len(text) < 50:
            raise forms.ValidationError('Опишите программу подробнее (не меньше 50 символов).')
        return text


class LessonForm(forms.ModelForm):
    class Meta:
        model = Lesson
        fields = ['order', 'title', 'content', 'video_url', 'duration_minutes', 'is_published']
        widgets = {'content': forms.Textarea(attrs={'rows': 12})}

    def __init__(self, *args, course=None, **kwargs):
        super().__init__(*args, **kwargs)
        if course is not None and not self.instance.pk:
            self.instance.course = course
            last = course.lessons.aggregate(m=Max('order'))['m'] or 0
            self.initial.setdefault('order', last + 1)

    def clean_order(self):
        order = self.cleaned_data['order']
        # поле course не входит в форму — уникальность номера урока проверяем явно
        if self.instance.course_id and Lesson.objects.filter(course_id=self.instance.course_id, order=order) \
                .exclude(pk=self.instance.pk).exists():
            raise forms.ValidationError('Урок с таким номером в курсе уже есть.')
        return order

    def clean_is_published(self):
        published = self.cleaned_data['is_published']
        lesson = self.instance
        if lesson.pk and not published and lesson.progress.exists():
            raise forms.ValidationError('Урок уже прошли студенты — снять его с публикации нельзя.')
        return published


class MaterialForm(forms.ModelForm):
    class Meta:
        model = Material
        fields = ['title', 'file', 'url']

    def __init__(self, *args, lesson=None, **kwargs):
        super().__init__(*args, **kwargs)
        if lesson is not None:
            self.instance.lesson = lesson


class AssignmentForm(forms.ModelForm):
    class Meta:
        model = Assignment
        fields = ['title', 'description', 'max_score', 'deadline', 'allow_late', 'late_penalty']
        widgets = {'description': forms.Textarea(attrs={'rows': 6}), 'deadline': DateTimeInput()}

    def __init__(self, *args, lesson=None, **kwargs):
        super().__init__(*args, **kwargs)
        if lesson is not None and not self.instance.pk:
            self.instance.lesson = lesson
        self.fields['deadline'].input_formats = ['%Y-%m-%dT%H:%M']

    def clean(self):
        cleaned = super().clean()
        deadline = cleaned.get('deadline')
        if deadline and 'deadline' in self.changed_data and deadline <= timezone.now():
            self.add_error('deadline', 'Срок сдачи должен быть в будущем.')
        if not cleaned.get('allow_late'):
            cleaned['late_penalty'] = 0
        elif cleaned.get('late_penalty') == 100:
            self.add_error('late_penalty', 'Штраф 100% обнуляет ответ — снимите флажок «Принимать после срока».')
        max_score = cleaned.get('max_score')
        if self.instance.pk and max_score and self.instance.submissions.filter(score__gt=max_score).exists():
            self.add_error('max_score', 'Есть ответы с баллом выше нового максимума.')
        return cleaned


# ---------------------------------------------------------------------------
# Формы студента и проверки
# ---------------------------------------------------------------------------

class SubmissionForm(forms.ModelForm):
    class Meta:
        model = Submission
        fields = ['text', 'file']
        widgets = {'text': forms.Textarea(attrs={'rows': 6})}

    def clean(self):
        cleaned = super().clean()
        if not (cleaned.get('text') or '').strip() and not cleaned.get('file'):
            raise forms.ValidationError('Напишите ответ или приложите файл.')
        return cleaned


class GradeForm(forms.Form):
    score = forms.DecimalField(label='Балл', min_value=0, max_digits=5, decimal_places=1)
    feedback = forms.CharField(label='Комментарий', required=False, widget=forms.Textarea(attrs={'rows': 3}))

    def __init__(self, *args, max_score=None, **kwargs):
        super().__init__(*args, **kwargs)
        if max_score:
            self.fields['score'].validators.append(MaxValueValidator(max_score))
            self.fields['score'].help_text = f'от 0 до {max_score}'


class FeedbackForm(forms.Form):
    feedback = forms.CharField(label='Что доработать', widget=forms.Textarea(attrs={'rows': 3}), min_length=10)


class RejectForm(forms.Form):
    comment = forms.CharField(label='Замечания', widget=forms.Textarea(attrs={'rows': 3}), min_length=10)


class ReviewForm(forms.ModelForm):
    rating = forms.TypedChoiceField(label='Оценка', coerce=int, choices=[(i, str(i)) for i in range(5, 0, -1)])

    class Meta:
        model = CourseReview
        fields = ['rating', 'text']
        widgets = {'text': forms.Textarea(attrs={'rows': 3})}

    def clean_text(self):
        text = self.cleaned_data['text'].strip()
        if len(text) < 10:
            raise forms.ValidationError('Отзыв слишком короткий (минимум 10 символов).')
        return text


# ---------------------------------------------------------------------------
# Поиск и фильтрация
# ---------------------------------------------------------------------------

class CourseFilterForm(forms.Form):
    SORT = [('title', 'по названию'), ('-rating', 'по рейтингу'), ('-students', 'по числу студентов'),
            ('-published', 'новые')]
    q = forms.CharField(label='Поиск', required=False)
    category = forms.ModelChoiceField(label='Категория', required=False, queryset=Category.objects.all())
    level = forms.ChoiceField(label='Уровень', required=False, choices=[('', 'любой')] + list(Course.Level.choices))
    teacher = forms.ModelChoiceField(label='Преподаватель', required=False,
                                     queryset=User.objects.filter(role=User.Role.TEACHER))
    weeks_max = forms.IntegerField(label='Не длиннее, недель', required=False, min_value=1, max_value=52)
    free_only = forms.BooleanField(label='Есть места', required=False)
    sort = forms.ChoiceField(label='Сортировка', required=False, choices=SORT)


class SubmissionFilterForm(forms.Form):
    course = forms.ModelChoiceField(label='Курс', required=False, queryset=Course.objects.none())
    status = forms.ChoiceField(label='Статус', required=False,
                               choices=[('', 'все')] + list(Submission.Status.choices))
    late = forms.BooleanField(label='Только с опозданием', required=False)
    q = forms.CharField(label='Студент', required=False)

    def __init__(self, *args, courses=None, **kwargs):
        super().__init__(*args, **kwargs)
        if courses is not None:
            self.fields['course'].queryset = courses


class LogFilterForm(forms.Form):
    MODEL_CHOICES = [('', 'Все'), ('course', 'Курсы'), ('enrollment', 'Записи на курсы'),
                     ('submission', 'Ответы на задания')]
    model = forms.ChoiceField(label='Объект', required=False, choices=MODEL_CHOICES)
    action = forms.ChoiceField(label='Действие', required=False,
                               choices=[('', 'Все')] + list(OperationLog.Action.choices))
    user = forms.CharField(label='Пользователь', required=False)
