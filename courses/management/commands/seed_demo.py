"""Заполнение базы демонстрационными данными.

python manage.py seed_demo          — заполнить пустую базу
python manage.py seed_demo --flush  — удалить данные и заполнить заново
"""
import random
import secrets
from datetime import timedelta
from decimal import Decimal

from django.core.management.base import BaseCommand
from django.db import transaction
from django.utils import timezone

from accounts.models import User
from courses import services
from courses.history import log_operation, notify
from courses.models import (Assignment, Category, Course, CourseReview, Enrollment, Lesson, LessonProgress,
                            Material, Notification, OperationLog, Submission)

PASSWORD = secrets.token_urlsafe(16)

CATEGORIES = ['Программирование', 'Веб-разработка', 'Базы данных', 'Математика', 'Иностранные языки']

TEACHERS = [
    ('sergeev', 'Сергеев', 'Андрей', 'Викторович', 'доцент кафедры ИТ, канд. техн. наук'),
    ('lebedeva', 'Лебедева', 'Ольга', 'Николаевна', 'старший преподаватель'),
    ('kovalev', 'Ковалёв', 'Максим', 'Игоревич', 'преподаватель, backend-разработчик'),
]

STUDENTS = [('ivanov', 'Иванов', 'Кирилл'), ('smirnova', 'Смирнова', 'Алина'), ('popov', 'Попов', 'Даниил'),
            ('volkova', 'Волкова', 'Софья'), ('sokolov', 'Соколов', 'Артём'), ('morozova', 'Морозова', 'Ева'),
            ('novikov', 'Новиков', 'Матвей'), ('fedorova', 'Фёдорова', 'Вероника'), ('egorov', 'Егоров', 'Илья'),
            ('pavlova', 'Павлова', 'Дарья'), ('kozlov', 'Козлов', 'Тимур'), ('orlova', 'Орлова', 'Полина')]

# (название, категория, преподаватель, уровень, недель, мест, по порядку, статус, уроки[(тема, [задания(название, макс)])])
COURSES = [
    ('Основы программирования на Python', 'Программирование', 'sergeev', 'beginner', 6, None, True, 'published', [
        ('Установка Python и первая программа', [('Программа «Привет, мир»', 5)]),
        ('Переменные и типы данных', []),
        ('Условия и циклы', [('Таблица умножения', 10)]),
        ('Функции', []),
        ('Списки и словари', [('Частотный словарь', 10)]),
        ('Работа с файлами', [('Подсчёт строк в файле', 10)]),
    ]),
    ('Веб-разработка на Django', 'Веб-разработка', 'kovalev', 'intermediate', 8, 15, True, 'published', [
        ('Структура проекта Django', []),
        ('Модели и миграции', [('Модель «Книга»', 10)]),
        ('Представления и маршруты', []),
        ('Шаблоны и наследование', [('Базовый шаблон сайта', 10)]),
        ('Формы и валидация', [('Форма регистрации', 15)]),
    ]),
    ('SQL и реляционные базы данных', 'Базы данных', 'sergeev', 'beginner', 5, None, True, 'published', [
        ('Реляционная модель данных', []),
        ('Запрос SELECT и фильтрация', [('Выборка по условиям', 10)]),
        ('Соединения таблиц', [('Запросы с JOIN', 10)]),
        ('Группировка и агрегатные функции', [('Отчёт с GROUP BY', 10)]),
        ('Нормализация', []),
    ]),
    ('Математический анализ: пределы и производные', 'Математика', 'lebedeva', 'intermediate', 6, 25, False,
     'published', [
        ('Числовые последовательности', [('Пределы последовательностей', 10)]),
        ('Предел функции', []),
        ('Производная и её смысл', [('Вычисление производных', 10)]),
        ('Исследование функции', []),
    ]),
    ('Английский язык для IT-специалистов', 'Иностранные языки', 'lebedeva', 'beginner', 4, None, False,
     'published', [
        ('IT-лексика: железо и программы', [('Перевод терминов', 5)]),
        ('Чтение документации', []),
        ('Деловая переписка', [('Письмо коллеге', 10)]),
    ]),
    ('Алгоритмы и структуры данных', 'Программирование', 'kovalev', 'advanced', 10, None, True, 'review', [
        ('Оценка сложности алгоритмов', [('Анализ сложности', 10)]),
        ('Сортировки', [('Сравнение сортировок', 10)]),
    ]),
    ('Введение в машинное обучение', 'Программирование', 'sergeev', 'advanced', 8, None, True, 'draft', [
        ('Что такое машинное обучение', []),
    ]),
]

ANSWERS = ['Решение приложено ниже, все проверки проходят.', 'Выполнил задание по шагам из урока, результат в тексте.',
           'Код и пояснения к решению: использовал материал урока.', 'Ответ с разбором каждого пункта условия.']
FEEDBACK_OK = ['Хорошая работа.', 'Верно, но можно оформить аккуратнее.', 'Отлично, замечаний нет.', '']
FEEDBACK_RETURN = ['Не обработан случай пустого ввода, доработайте.', 'Решение неполное: нет второй части задания.']
REVIEWS = {5: 'Понятная подача материала и полезные задания, рекомендую.',
           4: 'Хороший курс, но некоторым урокам не хватает примеров.',
           3: 'Нормально, хотя темп показался слишком быстрым.'}


def lesson_text(course, title):
    return (f'Тема урока: {title}.\n\n'
            f'В этом уроке курса «{course}» разбираются основные понятия темы «{title.lower()}», '
            f'приводятся примеры и типичные ошибки.\n\n'
            f'1. Теория: определения и ключевые идеи.\n2. Разбор примеров.\n3. Вопросы для самопроверки.\n\n'
            f'После изучения материала выполните задания урока, если они есть, и отметьте урок пройденным.')


class Command(BaseCommand):
    help = 'Заполняет платформу демонстрационными данными'

    def add_arguments(self, parser):
        parser.add_argument('--flush', action='store_true')

    @transaction.atomic
    def handle(self, *args, **options):
        if options['flush']:
            for model in (OperationLog, Notification, CourseReview, Submission, LessonProgress, Enrollment,
                          Material, Assignment, Lesson, Course, Category):
                model.objects.all().delete()
            User.objects.exclude(is_superuser=True).delete()
            User.objects.filter(username='admin').delete()
        elif Course.objects.exists():
            self.stdout.write(self.style.WARNING('Данные уже есть. Используйте --flush.'))
            return
        random.seed(11)
        self.now = timezone.now()

        User.objects.create_superuser('admin', 'admin@edu.local', PASSWORD, role=User.Role.MANAGER,
                                      last_name='Администратор', first_name='Системный')
        self.manager = User.objects.create_user('manager', 'manager@edu.local', PASSWORD, role=User.Role.MANAGER,
                                                last_name='Белова', first_name='Татьяна', patronymic='Сергеевна')
        self.teachers = {login: User.objects.create_user(
            login, f'{login}@edu.local', PASSWORD, role=User.Role.TEACHER, last_name=last, first_name=first,
            patronymic=patr, position=pos, bio=f'{pos}. Ведёт курсы на платформе с 2024 года.')
            for login, last, first, patr, pos in TEACHERS}
        self.students = [User.objects.create_user(login, f'{login}@mail.local', PASSWORD, last_name=last,
                                                  first_name=first) for login, last, first in STUDENTS]
        cats = {name: Category.objects.create(name=name) for name in CATEGORIES}

        for spec in COURSES:
            course = self.create_course(spec, cats)
            if course.status == Course.Status.PUBLISHED:
                self.simulate(course)

        self.stdout.write(self.style.SUCCESS(
            f'Готово. Пароль всех пользователей: {PASSWORD}. Логины: admin, manager, '
            + ', '.join(t[0] for t in TEACHERS) + ', ' + ', '.join(s[0] for s in STUDENTS)))

    # -----------------------------------------------------------------
    def create_course(self, spec, cats):
        title, cat, teacher, level, weeks, places, seq, status, lessons = spec
        teacher = self.teachers[teacher]
        course = Course.objects.create(
            title=title, category=cats[cat], teacher=teacher, level=level, duration_weeks=weeks,
            max_students=places, sequential=seq,
            description=f'Курс «{title}» рассчитан на {weeks} недель. Программа включает {len(lessons)} уроков '
                        f'с теорией, примерами и практическими заданиями, которые проверяет преподаватель.')
        log_operation(course, teacher, OperationLog.Action.CREATE, new_status=course.get_status_display())
        for order, (ltitle, assignments) in enumerate(lessons, 1):
            lesson = Lesson.objects.create(course=course, order=order, title=ltitle,
                                           content=lesson_text(title, ltitle), duration_minutes=random.choice([45, 60, 90]))
            Material.objects.create(lesson=lesson, title=f'Конспект: {ltitle}',
                                    url='https://docs.python.org/3/tutorial/' if 'Python' in title
                                    else 'https://ru.wikipedia.org/')
            for atitle, max_score in assignments:
                # сроки: у первых уроков — в прошлом (для опозданий), у последних — в будущем
                offset = -60 + order * 18
                Assignment.objects.create(lesson=lesson, title=atitle, max_score=max_score,
                                          description=f'Выполните задание «{atitle}» по материалам урока '
                                                      f'«{ltitle}». Приложите код или подробный ответ.',
                                          deadline=self.now + timedelta(days=offset), allow_late=True,
                                          late_penalty=random.choice([10, 20, 30]))
        if status in ('review', 'published'):
            services.submit_for_review(course, teacher)
        if status == 'published':
            services.approve_course(course, self.manager)
            Course.objects.filter(pk=course.pk).update(published_at=self.now - timedelta(days=90))
        return course

    def simulate(self, course):
        lessons = list(course.lessons.order_by('order'))
        group = random.sample(self.students, random.randint(6, min(10, course.max_students or 10)))
        for student in group:
            enrolled_at = self.now - timedelta(days=random.randint(30, 85))
            enrollment = Enrollment.objects.create(student=student, course=course)
            Enrollment.objects.filter(pk=enrollment.pk).update(enrolled_at=enrolled_at)
            enrollment.enrolled_at = enrolled_at   # иначе следующий save() вернёт текущую дату
            log_operation(enrollment, student, OperationLog.Action.CREATE, new_status='Обучается')
            # насколько далеко студент продвинулся: часть прошла весь курс
            reach = random.choice([len(lessons)] * 3 + list(range(1, len(lessons))))
            day = enrolled_at
            for lesson in lessons[:reach]:
                day += timedelta(days=random.randint(2, 6))
                if day > self.now:
                    break
                LessonProgress.objects.create(enrollment=enrollment, lesson=lesson)
                LessonProgress.objects.filter(enrollment=enrollment, lesson=lesson).update(completed_at=day)
                for a in lesson.assignments.all():
                    self.simulate_submission(a, student, day)
            if reach < len(lessons) and random.random() < 0.2:
                services.drop_course(enrollment, student)
                continue
            services.check_completion(enrollment)
            enrollment.refresh_from_db()
            if enrollment.status == Enrollment.Status.COMPLETED:
                Enrollment.objects.filter(pk=enrollment.pk).update(completed_at=day)
            if services.can_review(student, course) and random.random() < 0.6:
                rating = random.choice([5, 5, 4, 4, 3])
                review = CourseReview.objects.create(student=student, course=course, rating=rating,
                                                     text=REVIEWS[rating])
                CourseReview.objects.filter(pk=review.pk).update(created_at=min(day + timedelta(days=1), self.now))

    def simulate_submission(self, a, student, day):
        submitted = day + timedelta(hours=random.randint(2, 72))
        if submitted > self.now:
            return
        teacher = a.lesson.course.teacher
        is_late = a.deadline is not None and submitted > a.deadline
        sub = Submission.objects.create(assignment=a, student=student, text=random.choice(ANSWERS), is_late=is_late)
        Submission.objects.filter(pk=sub.pk).update(submitted_at=submitted)
        log_operation(sub, student, OperationLog.Action.CREATE, new_status='На проверке', comment='Попытка 1')
        roll = random.random()
        if roll < 0.12 and submitted < self.now - timedelta(days=3):
            # вернули на доработку, вторая попытка оценена
            checked = submitted + timedelta(hours=random.randint(5, 40))
            Submission.objects.filter(pk=sub.pk).update(status='returned', feedback=random.choice(FEEDBACK_RETURN),
                                                        graded_by=teacher, graded_at=checked)
            second_at = checked + timedelta(days=1)
            sub = Submission.objects.create(assignment=a, student=student, attempt=2, text=random.choice(ANSWERS),
                                            is_late=a.deadline is not None and second_at > a.deadline)
            Submission.objects.filter(pk=sub.pk).update(submitted_at=second_at)
            submitted = second_at
        elif roll > 0.9 or submitted > self.now - timedelta(days=1):
            return  # ещё ждёт проверки
        sub.refresh_from_db()
        score = Decimal(random.randint(int(a.max_score * 0.5), a.max_score))
        final = services.apply_penalty(score, a, sub.is_late)
        graded_at = min(submitted + timedelta(hours=random.randint(3, 60)), self.now)
        Submission.objects.filter(pk=sub.pk).update(status='graded', score=score, final_score=final,
                                                    feedback=random.choice(FEEDBACK_OK), graded_by=teacher,
                                                    graded_at=graded_at)
        sub.refresh_from_db()
        log_operation(sub, teacher, OperationLog.Action.STATUS, old_status='На проверке', new_status='Оценено',
                      comment=f'Оценка {score}')
        if random.random() < 0.3:
            notify(student, f'Задание «{a}» оценено: {final} из {a.max_score}.', sub.get_absolute_url())
