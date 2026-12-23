import os

from django.conf import settings
from django.core.exceptions import ValidationError


def validate_image_size(file):
    """Запрещает загрузку изображений больше MAX_IMAGE_SIZE."""
    limit = getattr(settings, 'MAX_IMAGE_SIZE', 2 * 1024 * 1024)
    if file and file.size > limit:
        raise ValidationError(f'Размер файла не должен превышать {limit // (1024 * 1024)} МБ.')


def validate_upload(file):
    """Учебные материалы и файлы ответов: допустимое расширение и размер."""
    if not file:
        return
    ext = os.path.splitext(file.name)[1].lower().lstrip('.')
    allowed = settings.ALLOWED_UPLOAD_EXTENSIONS
    if ext not in allowed:
        raise ValidationError(f'Недопустимый тип файла «.{ext}». Разрешены: {", ".join(allowed)}.')
    if file.size > settings.MAX_UPLOAD_SIZE:
        raise ValidationError(f'Файл больше {settings.MAX_UPLOAD_SIZE // (1024 * 1024)} МБ.')
