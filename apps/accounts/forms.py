from django import forms
from django.conf import settings
from django.contrib.auth import password_validation
from django.contrib.auth.forms import AuthenticationForm

from .models import User


def _input(placeholder, type_='text', autocomplete=None):
    attrs = {'placeholder': placeholder, 'class': 'field__input'}
    if autocomplete:
        attrs['autocomplete'] = autocomplete
    widget = {
        'text': forms.TextInput, 'email': forms.EmailInput, 'password': forms.PasswordInput,
    }[type_]
    return widget(attrs=attrs)


class RegistrationForm(forms.ModelForm):
    """Регистрация по макету: ФИО, университетская почта, номер, пароль ×2, согласие.

    Роль при самостоятельной регистрации всегда «студент»;
    преподавателей и модераторов назначает администратор.
    """

    full_name = forms.CharField(
        label='ФИО', max_length=300,
        widget=_input('Фамилия Имя Отчество', autocomplete='name'),
    )
    email = forms.EmailField(
        label='Университетская почта',
        widget=_input('Университетская почта', 'email', 'email'),
    )
    student_id = forms.CharField(
        label='Номер студенческого / табельный номер', max_length=32,
        widget=_input('Номер студенческого / табельный номер'),
    )
    password1 = forms.CharField(
        label='Пароль', strip=False,
        widget=_input('Пароль', 'password', 'new-password'),
        help_text=password_validation.password_validators_help_text_html(),
    )
    password2 = forms.CharField(
        label='Подтверждение пароля', strip=False,
        widget=_input('Подтверждение пароля', 'password', 'new-password'),
    )
    agree = forms.BooleanField(
        label='Я принимаю условия использования и даю согласие на обработку персональных данных',
        error_messages={'required': 'Необходимо принять условия использования.'},
    )

    class Meta:
        model = User
        fields = ['email', 'student_id']

    def clean_full_name(self):
        parts = self.cleaned_data['full_name'].split()
        if len(parts) < 2:
            raise forms.ValidationError('Укажите как минимум фамилию и имя.')
        return ' '.join(p.capitalize() for p in parts)

    def clean_email(self):
        email = self.cleaned_data['email'].strip().lower()
        domains = settings.UNIVERSITY_EMAIL_DOMAINS
        if domains and email.rsplit('@', 1)[-1] not in domains:
            raise forms.ValidationError(
                'Используйте университетскую почту (%s).' % ', '.join('@' + d for d in domains)
            )
        if User.objects.filter(email__iexact=email).exists():
            raise forms.ValidationError('Пользователь с такой почтой уже зарегистрирован.')
        return email

    def clean_student_id(self):
        sid = self.cleaned_data['student_id'].strip()
        if User.objects.filter(student_id__iexact=sid).exists():
            raise forms.ValidationError('Этот номер уже используется.')
        return sid

    def clean(self):
        cleaned = super().clean()
        p1, p2 = cleaned.get('password1'), cleaned.get('password2')
        if p1 and p2 and p1 != p2:
            self.add_error('password2', 'Пароли не совпадают.')
        return cleaned

    def _post_clean(self):
        super()._post_clean()
        password = self.cleaned_data.get('password1')
        if password:
            try:
                password_validation.validate_password(password, self.instance)
            except forms.ValidationError as error:
                self.add_error('password1', error)

    def save(self, commit=True):
        user = super().save(commit=False)
        parts = self.cleaned_data['full_name'].split()
        user.last_name, user.first_name = parts[0], parts[1]
        user.patronymic = ' '.join(parts[2:])
        user.username = self._unique_username(user.email.split('@')[0])
        user.role = User.Role.STUDENT
        user.set_password(self.cleaned_data['password1'])
        if commit:
            user.save()
        return user

    @staticmethod
    def _unique_username(base):
        username, n = base[:140], 1
        while User.objects.filter(username=username).exists():
            n += 1
            username = f'{base[:140]}{n}'
        return username


class LoginForm(AuthenticationForm):
    username = forms.EmailField(
        label='Университетская почта',
        widget=forms.EmailInput(attrs={'autofocus': True, 'class': 'field__input',
                                       'placeholder': 'Университетская почта', 'autocomplete': 'email'}),
    )
    password = forms.CharField(
        label='Пароль', strip=False,
        widget=_input('Пароль', 'password', 'current-password'),
    )
    error_messages = {
        'invalid_login': 'Неверная почта или пароль.',
        'inactive': 'Учётная запись отключена.',
    }


class ProfileForm(forms.ModelForm):
    """Личные данные и настройки доступности."""

    class Meta:
        model = User
        fields = ['last_name', 'first_name', 'patronymic', 'institute',
                  'font_scale', 'high_contrast', 'sign_by_default', 'subtitles_by_default']
        widgets = {
            'font_scale': forms.Select(choices=[(s, f'{s} %') for s in (100, 115, 130, 150, 175, 200)]),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        for name, field in self.fields.items():
            if not isinstance(field.widget, forms.CheckboxInput):
                field.widget.attrs.setdefault('class', 'field__input')
