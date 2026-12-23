from django.conf import settings
from django.contrib.contenttypes.fields import GenericForeignKey
from django.contrib.contenttypes.models import ContentType
from django.core.exceptions import ValidationError
from django.core.serializers.json import DjangoJSONEncoder
from django.core.validators import MaxValueValidator, MinValueValidator
from django.db import models
from django.db.models import Avg, Count, OuterRef, Q, Subquery
from django.urls import reverse
from django.utils import timezone

from .validators import validate_image_size, validate_upload


# ---------------------------------------------------------------------------
# Каталог курсов
# ---------------------------------------------------------------------------

class Category(models.Model):
    """Категория (направление) курсов."""

    name = models.CharField('Название', max_length=100, unique=True)
    description = models.TextField('Описание', blank=True)

    class Meta:
        verbose_name = 'Категория'
        verbose_name_plural = 'Категории'
        ordering = ['name']

    def __str__(self):
        return self.name


class CourseQuerySet(models.QuerySet):
    def published(self):
        return self.filter(status=Course.Status.PUBLISHED)

    def with_stats(self):
        """Число студентов, опубликованных уроков и средняя оценка курса.

        Оценка подставляется подзапросом, чтобы соединение с отзывами не умножало строки записей.
        """
        rating = CourseReview.objects.filter(course=OuterRef('pk')).values('course') \
            .annotate(a=Avg('rating')).values('a')
        return self.annotate(
            students_count=Count('enrollments', filter=Q(enrollments__status__in=Enrollment.COUNTED),
                                 distinct=True),
            lessons_count=Count('lessons', filter=Q(lessons__is_published=True), distinct=True),
            rating=Subquery(rating),
        )


class Course(models.Model):
    """Учебный курс. Публикуется после проверки администратором платформы."""

    class Status(models.TextChoices):
        DRAFT = 'draft', 'Черновик'
        REVIEW = 'review', 'На проверке'
        PUBLISHED = 'published', 'Опубликован'
        ARCHIVED = 'archived', 'В архиве'

    class Level(models.TextChoices):
        BEGINNER = 'beginner', 'Начальный'
        INTERMEDIATE = 'intermediate', 'Средний'
        ADVANCED = 'advanced', 'Продвинутый'

    title = models.CharField('Название', max_length=200)
    description = models.TextField('Описание и программа')
    category = models.ForeignKey(Category, on_delete=models.PROTECT, related_name='courses',
                                 verbose_name='Категория')
    teacher = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name='courses',
                                verbose_name='Преподаватель')
    level = models.CharField('Уровень', max_length=15, choices=Level.choices, default=Level.BEGINNER)
    duration_weeks = models.PositiveSmallIntegerField(
        'Продолжительность, недель', validators=[MinValueValidator(1), MaxValueValidator(52)])
    max_students = models.PositiveSmallIntegerField(
        'Мест на курсе', null=True, blank=True, validators=[MinValueValidator(1)],
        help_text='Пусто — без ограничения.')
    sequential = models.BooleanField('Уроки строго по порядку', default=True,
                                     help_text='Следующий урок открывается после прохождения предыдущего.')
    image = models.ImageField('Обложка', upload_to='courses/', blank=True, validators=[validate_image_size])
    status = models.CharField('Статус', max_length=10, choices=Status.choices, default=Status.DRAFT,
                              db_index=True)
    review_comment = models.TextField('Замечания администратора', blank=True)
    created_at = models.DateTimeField('Создан', auto_now_add=True)
    published_at = models.DateTimeField('Опубликован', null=True, blank=True)

    objects = CourseQuerySet.as_manager()

    class Meta:
        verbose_name = 'Курс'
        verbose_name_plural = 'Курсы'
        ordering = ['title']
        constraints = [
            models.UniqueConstraint(fields=['teacher', 'title'], name='unique_course_title_per_teacher',
                                    violation_error_message='У вас уже есть курс с таким названием.'),
        ]

    def __str__(self):
        return self.title

    def get_absolute_url(self):
        return reverse('courses:course_detail', args=[self.pk])

    @property
    def is_editable(self):
        return self.status in (self.Status.DRAFT, self.Status.PUBLISHED)

    def published_lessons(self):
        return self.lessons.filter(is_published=True).order_by('order')

    def active_students(self):
        return self.enrollments.filter(status=Enrollment.Status.ACTIVE).count()

    def places_left(self):
        if self.max_students is None:
            return None
        return max(self.max_students - self.active_students(), 0)


class Lesson(models.Model):
    """Урок курса."""

    course = models.ForeignKey(Course, on_delete=models.CASCADE, related_name='lessons', verbose_name='Курс')
    order = models.PositiveSmallIntegerField('Номер', validators=[MinValueValidator(1)])
    title = models.CharField('Тема', max_length=200)
    content = models.TextField('Содержание')
    video_url = models.URLField('Видео', blank=True)
    duration_minutes = models.PositiveSmallIntegerField('Длительность, мин', default=45,
                                                        validators=[MinValueValidator(5), MaxValueValidator(600)])
    is_published = models.BooleanField('Опубликован', default=True)

    class Meta:
        verbose_name = 'Урок'
        verbose_name_plural = 'Уроки'
        ordering = ['course', 'order']
        constraints = [
            models.UniqueConstraint(fields=['course', 'order'], name='unique_lesson_order',
                                    violation_error_message='Урок с таким номером в курсе уже есть.'),
        ]

    def __str__(self):
        return f'{self.order}. {self.title}'

    def get_absolute_url(self):
        return reverse('courses:lesson_detail', args=[self.pk])


class Material(models.Model):
    """Учебный материал урока: файл или ссылка."""

    lesson = models.ForeignKey(Lesson, on_delete=models.CASCADE, related_name='materials', verbose_name='Урок')
    title = models.CharField('Название', max_length=200)
    file = models.FileField('Файл', upload_to='materials/', blank=True, validators=[validate_upload])
    url = models.URLField('Ссылка', blank=True)
    created_at = models.DateTimeField('Добавлен', auto_now_add=True)

    class Meta:
        verbose_name = 'Учебный материал'
        verbose_name_plural = 'Учебные материалы'
        ordering = ['lesson', 'title']
        constraints = [
            models.CheckConstraint(condition=~Q(file='') | ~Q(url=''), name='material_file_or_url'),
        ]

    def __str__(self):
        return self.title

    def clean(self):
        if not self.file and not self.url:
            raise ValidationError('Загрузите файл или укажите ссылку.')
        if self.file and self.url:
            raise ValidationError('Укажите что-то одно: файл или ссылку.')


class Assignment(models.Model):
    """Задание к уроку."""

    lesson = models.ForeignKey(Lesson, on_delete=models.CASCADE, related_name='assignments', verbose_name='Урок')
    title = models.CharField('Название', max_length=200)
    description = models.TextField('Условие')
    max_score = models.PositiveSmallIntegerField('Максимальный балл', default=10,
                                                 validators=[MinValueValidator(1), MaxValueValidator(100)])
    deadline = models.DateTimeField('Срок сдачи', null=True, blank=True)
    allow_late = models.BooleanField('Принимать после срока', default=True)
    late_penalty = models.PositiveSmallIntegerField('Штраф за опоздание, %', default=20,
                                                    validators=[MaxValueValidator(100)])
    created_at = models.DateTimeField('Создано', auto_now_add=True)

    class Meta:
        verbose_name = 'Задание'
        verbose_name_plural = 'Задания'
        ordering = ['lesson__order', 'pk']
        constraints = [
            models.CheckConstraint(condition=Q(max_score__gt=0), name='assignment_max_score_positive'),
            models.CheckConstraint(condition=Q(late_penalty__lte=100), name='assignment_penalty_le_100'),
        ]

    def __str__(self):
        return self.title

    def get_absolute_url(self):
        return reverse('courses:assignment_detail', args=[self.pk])

    @property
    def course(self):
        return self.lesson.course

    @property
    def is_overdue(self):
        return self.deadline is not None and timezone.now() > self.deadline


# ---------------------------------------------------------------------------
# Обучение студентов
# ---------------------------------------------------------------------------

class Enrollment(models.Model):
    """Запись студента на курс; хранит итог обучения."""

    class Status(models.TextChoices):
        ACTIVE = 'active', 'Обучается'
        COMPLETED = 'completed', 'Завершил'
        DROPPED = 'dropped', 'Покинул курс'

    COUNTED = [Status.ACTIVE, Status.COMPLETED]

    student = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name='enrollments',
                                verbose_name='Студент')
    course = models.ForeignKey(Course, on_delete=models.CASCADE, related_name='enrollments', verbose_name='Курс')
    status = models.CharField('Статус', max_length=10, choices=Status.choices, default=Status.ACTIVE,
                              db_index=True)
    enrolled_at = models.DateTimeField('Записан', auto_now_add=True)
    completed_at = models.DateTimeField('Завершил', null=True, blank=True)
    final_score = models.DecimalField('Итоговый результат, %', max_digits=5, decimal_places=1, null=True,
                                      blank=True)
    grade = models.PositiveSmallIntegerField('Оценка', null=True, blank=True,
                                             validators=[MinValueValidator(2), MaxValueValidator(5)])

    class Meta:
        verbose_name = 'Запись на курс'
        verbose_name_plural = 'Записи на курсы'
        ordering = ['-enrolled_at']
        constraints = [
            models.UniqueConstraint(fields=['student', 'course'], condition=Q(status__in=['active', 'completed']),
                                    name='one_enrollment_per_course'),
            models.CheckConstraint(condition=Q(final_score__isnull=True) | Q(final_score__gte=0, final_score__lte=100),
                                   name='final_score_0_100'),
        ]

    def __str__(self):
        return f'{self.student} — {self.course}'

    def get_absolute_url(self):
        return reverse('courses:enrollment_detail', args=[self.pk])

    def completed_lesson_ids(self):
        return set(self.progress.values_list('lesson_id', flat=True))

    def progress_percent(self, *, done=None, total=None):
        # Завершение фиксирует результат по программе на момент прохождения.
        if self.status == self.Status.COMPLETED:
            return 100
        if total is None:
            total = self.course.lessons.filter(is_published=True).count()
        if not total:
            return 0
        if done is None:
            done = self.progress.filter(lesson__is_published=True).count()
        return round(done * 100 / total)


class LessonProgress(models.Model):
    """Отметка о прохождении урока — основа отслеживания прогресса."""

    enrollment = models.ForeignKey(Enrollment, on_delete=models.CASCADE, related_name='progress',
                                   verbose_name='Запись на курс')
    lesson = models.ForeignKey(Lesson, on_delete=models.CASCADE, related_name='progress', verbose_name='Урок')
    completed_at = models.DateTimeField('Пройден', auto_now_add=True)

    class Meta:
        verbose_name = 'Пройденный урок'
        verbose_name_plural = 'Прогресс по урокам'
        constraints = [
            models.UniqueConstraint(fields=['enrollment', 'lesson'], name='unique_lesson_progress'),
        ]

    def __str__(self):
        return f'{self.enrollment.student}: {self.lesson}'


class Submission(models.Model):
    """Ответ студента на задание. Каждая повторная сдача — новая попытка."""

    class Status(models.TextChoices):
        SUBMITTED = 'submitted', 'На проверке'
        RETURNED = 'returned', 'На доработке'
        GRADED = 'graded', 'Оценено'

    assignment = models.ForeignKey(Assignment, on_delete=models.CASCADE, related_name='submissions',
                                   verbose_name='Задание')
    student = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name='submissions',
                                verbose_name='Студент')
    attempt = models.PositiveSmallIntegerField('Попытка', default=1)
    text = models.TextField('Ответ', blank=True)
    file = models.FileField('Файл', upload_to='submissions/', blank=True, validators=[validate_upload])
    submitted_at = models.DateTimeField('Сдано', auto_now_add=True)
    is_late = models.BooleanField('С опозданием', default=False)
    status = models.CharField('Статус', max_length=10, choices=Status.choices, default=Status.SUBMITTED,
                              db_index=True)
    score = models.DecimalField('Балл', max_digits=5, decimal_places=1, null=True, blank=True)
    final_score = models.DecimalField('Балл с учётом штрафа', max_digits=5, decimal_places=1, null=True,
                                      blank=True)
    feedback = models.TextField('Комментарий преподавателя', blank=True)
    graded_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True,
                                  related_name='+', verbose_name='Проверил')
    graded_at = models.DateTimeField('Проверено', null=True, blank=True)

    class Meta:
        verbose_name = 'Ответ на задание'
        verbose_name_plural = 'Ответы на задания'
        ordering = ['-submitted_at']
        constraints = [
            models.UniqueConstraint(fields=['assignment', 'student', 'attempt'], name='unique_submission_attempt'),
            # одновременно не больше одного ответа на проверке и одного оценённого
            models.UniqueConstraint(fields=['assignment', 'student'], condition=Q(status='submitted'),
                                    name='one_pending_submission'),
            models.UniqueConstraint(fields=['assignment', 'student'], condition=Q(status='graded'),
                                    name='one_graded_submission'),
            models.CheckConstraint(condition=Q(score__isnull=True) | Q(score__gte=0), name='score_not_negative'),
            models.CheckConstraint(condition=~Q(text='') | ~Q(file=''), name='submission_text_or_file'),
        ]

    def __str__(self):
        return f'{self.student}: {self.assignment} (попытка {self.attempt})'

    def get_absolute_url(self):
        return reverse('courses:submission_detail', args=[self.pk])


class CourseReview(models.Model):
    """Отзыв студента о курсе."""

    student = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name='course_reviews',
                                verbose_name='Студент')
    course = models.ForeignKey(Course, on_delete=models.CASCADE, related_name='reviews', verbose_name='Курс')
    rating = models.PositiveSmallIntegerField('Оценка', validators=[MinValueValidator(1), MaxValueValidator(5)])
    text = models.TextField('Отзыв', max_length=3000)
    created_at = models.DateTimeField('Создан', auto_now_add=True)

    class Meta:
        verbose_name = 'Отзыв о курсе'
        verbose_name_plural = 'Отзывы о курсах'
        ordering = ['-created_at']
        constraints = [
            models.UniqueConstraint(fields=['student', 'course'], name='one_review_per_course'),
            models.CheckConstraint(condition=Q(rating__gte=1, rating__lte=5), name='course_rating_1_5'),
        ]

    def __str__(self):
        return f'{self.student} о «{self.course}»: {self.rating}'


# ---------------------------------------------------------------------------
# Уведомления и журнал операций
# ---------------------------------------------------------------------------

class Notification(models.Model):
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name='notifications',
                             verbose_name='Получатель')
    text = models.CharField('Текст', max_length=300)
    url = models.CharField('Ссылка', max_length=200, blank=True)
    is_read = models.BooleanField('Прочитано', default=False)
    created_at = models.DateTimeField('Создано', auto_now_add=True)

    class Meta:
        verbose_name = 'Уведомление'
        verbose_name_plural = 'Уведомления'
        ordering = ['-created_at']

    def __str__(self):
        return self.text


class OperationLog(models.Model):
    """Журнал операций: кто, когда и что изменил; хранит снимок состояния объекта до изменения."""

    class Action(models.TextChoices):
        CREATE = 'create', 'Создание'
        UPDATE = 'update', 'Изменение'
        STATUS = 'status', 'Смена статуса'
        DELETE = 'delete', 'Удаление'

    content_type = models.ForeignKey(ContentType, on_delete=models.CASCADE, verbose_name='Тип объекта')
    object_id = models.PositiveBigIntegerField('ID объекта')
    obj = GenericForeignKey('content_type', 'object_id')
    object_repr = models.CharField('Объект', max_length=200)
    action = models.CharField('Действие', max_length=10, choices=Action.choices)
    old_status = models.CharField('Старый статус', max_length=30, blank=True)
    new_status = models.CharField('Новый статус', max_length=30, blank=True)
    snapshot = models.JSONField('Предыдущее состояние', encoder=DjangoJSONEncoder, default=dict, blank=True)
    comment = models.CharField('Комментарий', max_length=255, blank=True)
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True,
                             related_name='operations', verbose_name='Пользователь')
    created_at = models.DateTimeField('Время', auto_now_add=True, db_index=True)

    class Meta:
        verbose_name = 'Запись журнала'
        verbose_name_plural = 'Журнал операций'
        ordering = ['-created_at', '-pk']
        indexes = [models.Index(fields=['content_type', 'object_id'])]

    def __str__(self):
        return f'{self.get_action_display()}: {self.object_repr}'
