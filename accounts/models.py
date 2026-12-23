from django.contrib.auth.models import AbstractUser
from django.db import models
from django.urls import reverse

from courses.validators import validate_image_size


class User(AbstractUser):
    """Пользователь платформы. Роль определяет доступные функции."""

    class Role(models.TextChoices):
        STUDENT = 'student', 'Студент'
        TEACHER = 'teacher', 'Преподаватель'
        MANAGER = 'manager', 'Администратор платформы'

    role = models.CharField('Роль', max_length=10, choices=Role.choices, default=Role.STUDENT)
    patronymic = models.CharField('Отчество', max_length=150, blank=True)
    position = models.CharField('Должность, учёная степень', max_length=200, blank=True)
    bio = models.TextField('О себе', blank=True, max_length=2000)
    avatar = models.ImageField('Фото', upload_to='avatars/', blank=True, validators=[validate_image_size])

    class Meta:
        verbose_name = 'Пользователь'
        verbose_name_plural = 'Пользователи'
        ordering = ['last_name', 'first_name']

    def __str__(self):
        return self.full_name or self.username

    @property
    def full_name(self):
        return ' '.join(p for p in [self.last_name, self.first_name, self.patronymic] if p)

    @property
    def is_student(self):
        return self.role == self.Role.STUDENT

    @property
    def is_teacher(self):
        return self.role == self.Role.TEACHER

    @property
    def is_manager(self):
        # суперпользователь имеет все права администратора платформы
        return self.role == self.Role.MANAGER or self.is_superuser

    def get_absolute_url(self):
        return reverse('courses:teacher_detail', args=[self.pk])
