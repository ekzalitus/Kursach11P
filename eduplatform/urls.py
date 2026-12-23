from django.conf import settings
from django.conf.urls.static import static
from django.contrib import admin
from django.urls import include, path
from courses import views

admin.site.site_header = 'Платформа онлайн-обучения — администрирование'
admin.site.site_title = 'Платформа онлайн-обучения'
admin.site.index_title = 'Управление данными'

urlpatterns = [
    path('media/submissions/<str:filename>', views.submission_file, name='submission_file'),
    path('media/materials/<str:filename>', views.material_file, name='material_file'),
    path('admin/', admin.site.urls),
    path('accounts/', include('accounts.urls')),
    path('reports/', include('reports.urls')),
    path('', include('courses.urls')),
]

if settings.DEBUG:
    # Только публичные изображения. Файлы уроков и ответов обслуживают представления выше.
    for folder in ('avatars', 'courses'):
        urlpatterns += static(f'{settings.MEDIA_URL}{folder}/', document_root=settings.MEDIA_ROOT / folder)
