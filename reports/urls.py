from django.urls import path

from . import views

app_name = 'reports'

urlpatterns = [
    path('', views.dashboard, name='dashboard'),
    path('courses.csv', views.export_courses_csv, name='courses_csv'),
]
