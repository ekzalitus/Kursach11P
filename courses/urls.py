from django.urls import path

from . import views

app_name = 'courses'

urlpatterns = [
    path('', views.home, name='home'),

    path('courses/', views.course_list, name='course_list'),
    path('courses/add/', views.course_create, name='course_add'),
    path('courses/<int:pk>/', views.course_detail, name='course_detail'),
    path('courses/<int:pk>/edit/', views.course_edit, name='course_edit'),
    path('courses/<int:pk>/delete/', views.course_delete, name='course_delete'),
    path('courses/<int:pk>/submit/', views.course_submit, name='course_submit'),
    path('courses/<int:pk>/approve/', views.course_approve, name='course_approve'),
    path('courses/<int:pk>/reject/', views.course_reject, name='course_reject'),
    path('courses/<int:pk>/archive/', views.course_archive, name='course_archive'),
    path('courses/<int:pk>/enroll/', views.course_enroll, name='course_enroll'),
    path('courses/<int:pk>/review/', views.review_add, name='review_add'),
    path('courses/<int:pk>/gradebook/', views.gradebook_view, name='gradebook'),
    path('courses/<int:course_pk>/lessons/add/', views.lesson_create, name='lesson_add'),

    path('lessons/<int:pk>/', views.lesson_detail, name='lesson_detail'),
    path('lessons/<int:pk>/edit/', views.lesson_edit, name='lesson_edit'),
    path('lessons/<int:pk>/delete/', views.lesson_delete, name='lesson_delete'),
    path('lessons/<int:pk>/complete/', views.lesson_complete, name='lesson_complete'),
    path('lessons/<int:lesson_pk>/materials/add/', views.material_create, name='material_add'),
    path('lessons/<int:lesson_pk>/assignments/add/', views.assignment_create, name='assignment_add'),
    path('materials/<int:pk>/delete/', views.material_delete, name='material_delete'),

    path('assignments/<int:pk>/', views.assignment_detail, name='assignment_detail'),
    path('assignments/<int:pk>/edit/', views.assignment_edit, name='assignment_edit'),
    path('assignments/<int:pk>/delete/', views.assignment_delete, name='assignment_delete'),
    path('assignments/<int:pk>/submit/', views.assignment_submit, name='assignment_submit'),

    path('submissions/', views.submission_list, name='submission_list'),
    path('submissions/<int:pk>/', views.submission_detail, name='submission_detail'),
    path('submissions/<int:pk>/grade/', views.submission_grade, name='submission_grade'),
    path('submissions/<int:pk>/return/', views.submission_return, name='submission_return'),

    path('enrollments/<int:pk>/', views.enrollment_detail, name='enrollment_detail'),
    path('enrollments/<int:pk>/drop/', views.enrollment_drop, name='enrollment_drop'),

    path('teachers/', views.teacher_list, name='teacher_list'),
    path('teachers/add/', views.teacher_create, name='teacher_add'),
    path('teachers/<int:pk>/', views.teacher_detail, name='teacher_detail'),
    path('students/', views.student_list, name='student_list'),
    path('students/<int:pk>/', views.student_detail, name='student_detail'),

    path('log/', views.log_list, name='log_list'),
    path('log/<int:pk>/', views.log_detail, name='log_detail'),
    path('notifications/', views.notification_list, name='notifications'),
    path('notifications/<int:pk>/', views.notification_open, name='notification_open'),
]
