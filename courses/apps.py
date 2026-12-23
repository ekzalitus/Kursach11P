from django.apps import AppConfig


class CoursesConfig(AppConfig):
    default_auto_field = 'django.db.models.BigAutoField'
    name = 'courses'
    verbose_name = 'Обучение'

    def ready(self):
        from . import sqlite_unicode
        sqlite_unicode.setup()
