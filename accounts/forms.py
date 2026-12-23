from django import forms
from django.contrib.auth.forms import UserCreationForm

from .models import User


class EmailUniqueMixin:
    def clean_email(self):
        email = (self.cleaned_data.get('email') or '').strip().lower()
        if email and User.objects.filter(email__iexact=email).exclude(pk=self.instance.pk).exists():
            raise forms.ValidationError('Пользователь с таким e-mail уже зарегистрирован.')
        return email


class RegisterForm(EmailUniqueMixin, UserCreationForm):
    """Регистрация студента. Преподавателей создаёт администратор платформы."""

    class Meta:
        model = User
        fields = ['username', 'last_name', 'first_name', 'patronymic', 'email']

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        for name in ('last_name', 'first_name', 'email'):
            self.fields[name].required = True

    def save(self, commit=True):
        user = super().save(commit=False)
        user.role = User.Role.STUDENT
        if commit:
            user.save()
        return user


class ProfileForm(EmailUniqueMixin, forms.ModelForm):
    class Meta:
        model = User
        fields = ['last_name', 'first_name', 'patronymic', 'email', 'position', 'bio', 'avatar']
        widgets = {'bio': forms.Textarea(attrs={'rows': 4})}

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields['email'].required = True
        if not self.instance.is_teacher:
            del self.fields['position']


class TeacherCreateForm(EmailUniqueMixin, UserCreationForm):
    """Администратор платформы создаёт учётную запись преподавателя."""

    class Meta:
        model = User
        fields = ['username', 'last_name', 'first_name', 'patronymic', 'email', 'position', 'bio']
        widgets = {'bio': forms.Textarea(attrs={'rows': 4})}

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        for name in ('last_name', 'first_name', 'email', 'position'):
            self.fields[name].required = True

    def save(self, commit=True):
        user = super().save(commit=False)
        user.role = User.Role.TEACHER
        if commit:
            user.save()
        return user
