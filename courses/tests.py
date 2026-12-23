from datetime import timedelta
from decimal import Decimal

from django.core.exceptions import PermissionDenied, ValidationError
from django.core.files.uploadedfile import SimpleUploadedFile
from django.db import IntegrityError, transaction
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from accounts.models import User
from courses import services
from courses.models import Assignment, Category, Course, Enrollment, Lesson, Material, Submission
from courses.selectors import filter_courses, gradebook, teachers_queryset
from reports.services import category_stats, course_stats, teacher_stats


class EduTestCase(TestCase):
    """Курс из двух уроков (во втором — задание на 10 баллов), преподаватель, два студента, администратор."""

    @classmethod
    def setUpTestData(cls):
        cls.manager = User.objects.create_user('m', password='x', role=User.Role.MANAGER)
        cls.teacher = User.objects.create_user('t', password='x', role=User.Role.TEACHER, last_name='Сергеев')
        cls.other_teacher = User.objects.create_user('t2', password='x', role=User.Role.TEACHER)
        cls.student = User.objects.create_user('s', password='x')
        cls.student2 = User.objects.create_user('s2', password='x')
        cls.cat = Category.objects.create(name='Программирование')
        cls.course = Course.objects.create(title='Основы Python', category=cls.cat, teacher=cls.teacher,
                                           duration_weeks=4, description='x' * 60, max_students=1,
                                           status=Course.Status.PUBLISHED)
        cls.l1 = Lesson.objects.create(course=cls.course, order=1, title='Введение', content='...')
        cls.l2 = Lesson.objects.create(course=cls.course, order=2, title='Циклы', content='...')
        cls.task = Assignment.objects.create(lesson=cls.l2, title='Таблица умножения', description='...',
                                             max_score=10, deadline=timezone.now() + timedelta(days=7),
                                             late_penalty=20)

    def enrolled(self):
        return services.enroll(self.student, self.course)


class PublicationTests(EduTestCase):
    def test_review_flow(self):
        draft = Course.objects.create(title='Черновик', category=self.cat, teacher=self.teacher,
                                      duration_weeks=2, description='y' * 60)
        with self.assertRaisesMessage(ValidationError, 'нет ни одного'):
            services.submit_for_review(draft, self.teacher)
        Lesson.objects.create(course=draft, order=1, title='Урок', content='...')
        services.submit_for_review(draft, self.teacher)
        with self.assertRaises(PermissionDenied):
            services.approve_course(draft, self.teacher)
        services.reject_course(draft, self.manager, 'Добавьте задания к урокам')
        self.assertEqual(draft.status, Course.Status.DRAFT)
        services.submit_for_review(draft, self.teacher)
        services.approve_course(draft, self.manager)
        self.assertEqual(draft.status, Course.Status.PUBLISHED)
        self.assertIsNotNone(draft.published_at)


class FormTests(EduTestCase):
    def test_duplicate_course_title_and_lesson_order(self):
        from courses.forms import CourseForm, LessonForm
        form = CourseForm(data={'title': 'основы python', 'category': self.cat.pk, 'level': 'beginner',
                                'duration_weeks': 2, 'description': 'd' * 60}, teacher=self.teacher)
        self.assertIn('title', form.errors)
        form = LessonForm(data={'order': 1, 'title': 'Дубль', 'content': '...', 'duration_minutes': 45},
                          course=self.course)
        self.assertIn('order', form.errors)


class EnrollmentTests(EduTestCase):
    def test_enroll_and_capacity(self):
        self.enrolled()
        with self.assertRaisesMessage(ValidationError, 'уже записаны'):
            services.enroll(self.student, self.course)
        with self.assertRaisesMessage(ValidationError, 'нет свободных мест'):
            services.enroll(self.student2, self.course)

    def test_teacher_cannot_enroll(self):
        with self.assertRaises(ValidationError):
            services.enroll(self.teacher, self.course)

    def test_sequential_lessons(self):
        e = self.enrolled()
        self.assertFalse(services.lesson_available(e, self.l2))
        with self.assertRaises(ValidationError):
            services.complete_lesson(e, self.l2, self.student)
        services.complete_lesson(e, self.l1, self.student)
        self.assertTrue(services.lesson_available(e, self.l2))
        self.assertEqual(e.progress_percent(), 50)

    def test_drop_frees_place(self):
        e = self.enrolled()
        services.drop_course(e, self.student)
        services.enroll(self.student2, self.course)


class SubmissionTests(EduTestCase):
    def open_lessons(self):
        e = self.enrolled()
        services.complete_lesson(e, self.l1, self.student)
        return e

    def test_cannot_submit_closed_lesson(self):
        self.enrolled()
        with self.assertRaisesMessage(ValidationError, 'не открыт'):
            services.submit_answer(self.student, self.task, 'ответ')

    def test_submit_grade_and_complete_course(self):
        e = self.open_lessons()
        sub = services.submit_answer(self.student, self.task, 'мой ответ')
        with self.assertRaisesMessage(ValidationError, 'на проверке'):
            services.submit_answer(self.student, self.task, 'ещё раз')
        with self.assertRaises(PermissionDenied):
            services.grade_submission(sub, self.other_teacher, 9)
        with self.assertRaises(ValidationError):
            services.grade_submission(sub, self.teacher, 11)
        services.grade_submission(sub, self.teacher, 9)
        services.complete_lesson(e, self.l2, self.student)
        e.refresh_from_db()
        self.assertEqual(e.status, Enrollment.Status.COMPLETED)
        self.assertEqual(e.final_score, Decimal('90.0'))
        self.assertEqual(e.grade, 5)

    def test_completed_course_keeps_result_after_new_lessons(self):
        e = self.open_lessons()
        sub = services.submit_answer(self.student, self.task, 'ответ')
        services.grade_submission(sub, self.teacher, 9)
        services.complete_lesson(e, self.l2, self.student)
        for order in (3, 4):
            extra = Lesson.objects.create(course=self.course, order=order, title=f'Урок {order}', content='...')
        e.refresh_from_db()
        self.assertEqual((e.status, e.progress_percent(), e.final_score, e.grade),
                         (Enrollment.Status.COMPLETED, 100, Decimal('90.0'), 5))
        self.assertEqual(gradebook(self.course)[1][0]['progress'], 100)
        self.client.force_login(self.student)
        self.assertContains(self.client.get(reverse('accounts:cabinet')), '100%')
        self.assertContains(self.client.get(e.get_absolute_url()), 'дополнительный')
        self.assertContains(self.client.get(extra.get_absolute_url()), 'Дополнительный урок')
        self.assertFalse(e.progress.filter(lesson=extra).exists())
        active = services.enroll(self.student2, self.course)
        self.assertFalse(services.lesson_available(active, extra))
        self.assertEqual(active.progress_percent(), 0)

    def test_return_and_resubmit(self):
        self.open_lessons()
        sub = services.submit_answer(self.student, self.task, 'черновик')
        with self.assertRaises(ValidationError):
            services.return_submission(sub, self.teacher, 'мало')
        services.return_submission(sub, self.teacher, 'Добавьте проверку ввода')
        second = services.submit_answer(self.student, self.task, 'исправленный ответ')
        self.assertEqual(second.attempt, 2)
        services.grade_submission(second, self.teacher, 10)
        with self.assertRaisesMessage(ValidationError, 'уже оценено'):
            services.submit_answer(self.student, self.task, 'третья попытка')

    def test_late_penalty(self):
        self.open_lessons()
        Assignment.objects.filter(pk=self.task.pk).update(deadline=timezone.now() - timedelta(days=1))
        self.task.refresh_from_db()
        sub = services.submit_answer(self.student, self.task, 'поздний ответ')
        self.assertTrue(sub.is_late)
        services.grade_submission(sub, self.teacher, 10)
        self.assertEqual(sub.final_score, Decimal('8.0'))

    def test_late_forbidden(self):
        self.open_lessons()
        Assignment.objects.filter(pk=self.task.pk).update(deadline=timezone.now() - timedelta(days=1),
                                                          allow_late=False)
        self.task.refresh_from_db()
        with self.assertRaisesMessage(ValidationError, 'Срок сдачи истёк'):
            services.submit_answer(self.student, self.task, 'ответ')

    def test_db_allows_one_pending(self):
        Submission.objects.create(assignment=self.task, student=self.student, text='a')
        with self.assertRaises(IntegrityError), transaction.atomic():
            Submission.objects.create(assignment=self.task, student=self.student, attempt=2, text='b')

    def test_grade_scale(self):
        self.assertEqual([services.grade_for(p) for p in (95, 85, 70, 60, 49)], [5, 5, 4, 3, 2])


class QueryTests(EduTestCase):
    def test_search_cyrillic_and_filters(self):
        self.assertEqual(list(filter_courses({'q': 'основы'})), [self.course])
        self.assertEqual(list(filter_courses({'q': 'циклы'})), [self.course])   # поиск по темам уроков
        self.assertEqual(list(filter_courses({'category': self.cat, 'weeks_max': 3})), [])

    def test_free_only_filter(self):
        self.enrolled()
        self.assertEqual(list(filter_courses({'free_only': True})), [])

    def test_unique_students_across_courses(self):
        self.enrolled()
        other = Course.objects.create(title='Ещё один курс', category=self.cat, teacher=self.teacher,
                                      duration_weeks=2, status=Course.Status.PUBLISHED)
        services.enroll(self.student, other)
        services.drop_course(services.enroll(self.student2, other), self.student2)
        today = timezone.localdate()
        self.assertEqual(teacher_stats(today, today, self.teacher).get().students, 1)
        self.assertEqual(teachers_queryset().get(pk=self.teacher.pk).students_count, 1)
        self.assertEqual(category_stats().get(pk=self.cat.pk).students_count, 1)
        services.enroll(self.student2, other)
        self.assertEqual(teacher_stats(today, today, self.teacher).get().students, 2)

    def test_reports(self):
        e = self.enrolled()
        services.complete_lesson(e, self.l1, self.student)
        sub = services.submit_answer(self.student, self.task, 'ответ')
        services.grade_submission(sub, self.teacher, 7)
        today = timezone.localdate()
        row = course_stats(today - timedelta(days=1), today).get(pk=self.course.pk)
        self.assertEqual((row.enrolled, row.completed), (1, 0))
        t = teacher_stats(today - timedelta(days=1), today, teacher=self.teacher).get()
        self.assertEqual(t.graded_count, 1)
        self.assertAlmostEqual(t.avg_score, 70.0)
        cat = category_stats().get(pk=self.cat.pk)
        self.assertEqual((cat.courses_count, cat.students_count), (1, 1))


@override_settings(STORAGES={
    'default': {'BACKEND': 'django.core.files.storage.InMemoryStorage'},
    'staticfiles': {'BACKEND': 'django.contrib.staticfiles.storage.StaticFilesStorage'},
})
class FileAccessTests(EduTestCase):
    def assert_download(self, user, url):
        self.client.force_login(user)
        response = self.client.get(url)
        self.assertEqual(response.status_code, 200)
        self.assertIn('attachment', response['Content-Disposition'])
        self.assertIn('no-store', response['Cache-Control'])
        self.assertEqual(b''.join(response.streaming_content), b'test')

    def test_submission_download_permissions(self):
        e = self.enrolled()
        services.complete_lesson(e, self.l1, self.student)
        sub = services.submit_answer(self.student, self.task, file=SimpleUploadedFile('ответ.txt', b'test'))
        url = sub.file.url
        self.assertEqual(self.client.get(url).status_code, 302)
        for user in (self.student2, self.other_teacher):
            self.client.force_login(user)
            self.assertEqual(self.client.get(url).status_code, 403)
        for user in (self.student, self.teacher, self.manager):
            self.assert_download(user, url)
        sub.file.delete(save=False)
        self.assertEqual(self.client.get(url).status_code, 404)

    def test_material_requires_access_to_lesson(self):
        material = Material.objects.create(lesson=self.l2, title='Текст', file=SimpleUploadedFile('a.txt', b'test'))
        url = material.file.url
        self.assertEqual(self.client.get(url).status_code, 302)
        self.client.force_login(self.student)
        self.assertEqual(self.client.get(url).status_code, 403)
        e = self.enrolled()
        self.assertEqual(self.client.get(url).status_code, 403)
        services.complete_lesson(e, self.l1, self.student)
        self.assert_download(self.student, url)
        services.drop_course(e, self.student)
        self.assertEqual(self.client.get(url).status_code, 403)
        self.assert_download(self.teacher, url)
        self.assert_download(self.manager, url)


class AccessTests(EduTestCase):
    def test_public_pages(self):
        for url in ('/', '/courses/', self.course.get_absolute_url(), '/teachers/', '/accounts/register/'):
            self.assertEqual(self.client.get(url).status_code, 200, url)

    def test_draft_hidden(self):
        draft = Course.objects.create(title='Скрытый', category=self.cat, teacher=self.teacher, duration_weeks=1,
                                      description='z' * 60)
        self.client.force_login(self.student)
        self.assertEqual(self.client.get(draft.get_absolute_url()).status_code, 403)

    def test_lesson_requires_enrollment(self):
        self.client.force_login(self.student2)
        r = self.client.get(self.l1.get_absolute_url())
        self.assertEqual(r.status_code, 302)

    def test_student_has_no_teacher_pages(self):
        self.client.force_login(self.student)
        for url in (reverse('courses:course_add'), reverse('courses:submission_list'), reverse('reports:dashboard'),
                    reverse('courses:gradebook', args=[self.course.pk]), reverse('courses:log_list')):
            self.assertEqual(self.client.get(url).status_code, 403, url)

    def test_other_teacher_cannot_edit(self):
        self.client.force_login(self.other_teacher)
        self.assertEqual(self.client.get(reverse('courses:course_edit', args=[self.course.pk])).status_code, 403)

    def test_foreign_submission_hidden(self):
        e = self.enrolled()
        services.complete_lesson(e, self.l1, self.student)
        sub = services.submit_answer(self.student, self.task, 'ответ')
        self.client.force_login(self.student2)
        self.assertEqual(self.client.get(sub.get_absolute_url()).status_code, 403)

    def test_register_creates_student(self):
        r = self.client.post(reverse('accounts:register'), {
            'username': 'newbie', 'last_name': 'Новиков', 'first_name': 'Иван', 'email': 'n@x.ru',
            'password1': 'Strong-pass-123', 'password2': 'Strong-pass-123'})
        self.assertEqual(r.status_code, 302)
        self.assertEqual(User.objects.get(username='newbie').role, User.Role.STUDENT)
