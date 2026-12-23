from django.contrib import admin
from django.contrib.auth.admin import UserAdmin as BaseUserAdmin

from .models import User


@admin.register(User)
class UserAdmin(BaseUserAdmin):
    list_display = ('username', 'last_name', 'first_name', 'email', 'role', 'is_active')
    list_filter = ('role', 'is_active', 'is_staff')
    search_fields = ('username', 'last_name', 'first_name', 'email')
    fieldsets = BaseUserAdmin.fieldsets + (
        ('Платформа', {'fields': ('role', 'patronymic', 'position', 'bio', 'avatar')}),
    )
    add_fieldsets = BaseUserAdmin.add_fieldsets + (('Платформа', {'fields': ('role',)}),)
