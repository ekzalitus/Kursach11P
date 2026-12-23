from django.contrib import admin, messages
from django.core.exceptions import ValidationError

from . import services
from .models import (Assignment, Category, Course, CourseReview, Enrollment, Lesson, LessonProgress, Material,
                     Notification, OperationLog, Submission)


@admin.register(Category)
class CategoryAdmin(admin.ModelAdmin):
    list_display = ('name',)
    search_fields = ('name',)


class LessonInline(admin.TabularInline):
    model = Lesson
    extra = 0
    fields = ('order', 'title', 'duration_minutes', 'is_published')
    show_change_link = True


@admin.register(Course)
class CourseAdmin(admin.ModelAdmin):
    list_display = ('title', 'teacher', 'category', 'level', 'status', 'students', 'published_at')
    list_filter = ('status', 'category', 'level')
    search_fields = ('title', 'teacher__last_name')
    readonly_fields = ('status', 'published_at', 'created_at')
    inlines = [LessonInline]
    actions = ['approve']

    def get_queryset(self, request):
        return super().get_queryset(request).select_related('teacher', 'category').with_stats()

    @admin.display(description='Студентов', ordering='students_count')
    def students(self, obj):
        return obj.students_count

    @admin.action(description='Одобрить и опубликовать')
    def approve(self, request, queryset):
        for course in queryset:
            try:
                services.approve_course(course, request.user)
            except ValidationError as exc:
                self.message_user(request, f'{course}: {" ".join(exc.messages)}', messages.WARNING)


class MaterialInline(admin.TabularInline):
    model = Material
    extra = 0


class AssignmentInline(admin.StackedInline):
    model = Assignment
    extra = 0


@admin.register(Lesson)
class LessonAdmin(admin.ModelAdmin):
    list_display = ('course', 'order', 'title', 'is_published')
    list_filter = ('is_published', 'course')
    search_fields = ('title', 'course__title')
    inlines = [MaterialInline, AssignmentInline]


@admin.register(Assignment)
class AssignmentAdmin(admin.ModelAdmin):
    list_display = ('title', 'lesson', 'max_score', 'deadline', 'allow_late', 'late_penalty')
    list_filter = ('allow_late', 'lesson__course')
    search_fields = ('title',)


@admin.register(Enrollment)
class EnrollmentAdmin(admin.ModelAdmin):
    list_display = ('student', 'course', 'status', 'enrolled_at', 'completed_at', 'final_score', 'grade')
    list_filter = ('status', 'course', 'grade')
    search_fields = ('student__last_name', 'course__title')
    readonly_fields = ('status', 'enrolled_at', 'completed_at', 'final_score', 'grade')


@admin.register(Submission)
class SubmissionAdmin(admin.ModelAdmin):
    list_display = ('assignment', 'student', 'attempt', 'status', 'is_late', 'score', 'final_score', 'submitted_at')
    list_filter = ('status', 'is_late', 'assignment__lesson__course')
    search_fields = ('student__last_name', 'assignment__title')
    readonly_fields = ('status', 'score', 'final_score', 'graded_by', 'graded_at', 'submitted_at', 'is_late')

    def has_add_permission(self, request):
        return False   # ответы сдаются только через сайт с проверкой правил


@admin.register(CourseReview)
class CourseReviewAdmin(admin.ModelAdmin):
    list_display = ('course', 'student', 'rating', 'created_at')
    list_filter = ('rating',)


admin.site.register(LessonProgress)


@admin.register(Notification)
class NotificationAdmin(admin.ModelAdmin):
    list_display = ('user', 'text', 'is_read', 'created_at')
    list_filter = ('is_read',)


@admin.register(OperationLog)
class OperationLogAdmin(admin.ModelAdmin):
    list_display = ('created_at', 'user', 'action', 'content_type', 'object_repr', 'old_status', 'new_status')
    list_filter = ('action', 'content_type')
    search_fields = ('object_repr', 'comment')

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False
