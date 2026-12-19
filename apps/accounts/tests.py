from io import StringIO

from django.contrib.auth.models import Group
from django.core import mail
from django.core.management import call_command
from django.test import RequestFactory, TestCase, override_settings
from django.urls import reverse
from django.views import View

from .models import AuditLog, User
from .permissions import MODERATORS_GROUP, ModeratorRequiredMixin, TeacherRequiredMixin

PASSWORD = 'Str0ng-Passw0rd!'


def reg_data(**over):
    data = {
        'full_name': 'иванов пётр сергеевич',
        'email': 'Ivanov.P@muiv.ru',
        'student_id': '2025-IT-001',
        'password1': PASSWORD,
        'password2': PASSWORD,
        'agree': 'on',
    }
    data.update(over)
    return data


class RegistrationTest(TestCase):
    def test_register_creates_student_and_logs_in(self):
        resp = self.client.post(reverse('register'), reg_data())
        self.assertRedirects(resp, reverse('home'))
        user = User.objects.get(email='ivanov.p@muiv.ru')
        self.assertEqual((user.last_name, user.first_name, user.patronymic), ('Иванов', 'Пётр', 'Сергеевич'))
        self.assertEqual(user.role, User.Role.STUDENT)
        self.assertFalse(user.is_staff)
        self.assertEqual(int(self.client.session['_auth_user_id']), user.pk)
        self.assertTrue(AuditLog.objects.filter(user=user, action='register').exists())

    def test_cannot_self_register_as_teacher(self):
        self.client.post(reverse('register'), reg_data(role='admin'))
        self.assertEqual(User.objects.get(email='ivanov.p@muiv.ru').role, User.Role.STUDENT)

    def test_non_university_email_rejected(self):
        resp = self.client.post(reverse('register'), reg_data(email='someone@gmail.com'))
        self.assertContains(resp, 'университетскую почту')
        self.assertFalse(User.objects.exists())

    @override_settings(UNIVERSITY_EMAIL_DOMAINS=[])
    def test_any_domain_when_restriction_disabled(self):
        self.client.post(reverse('register'), reg_data(email='someone@gmail.com'))
        self.assertTrue(User.objects.filter(email='someone@gmail.com').exists())

    def test_validation_errors(self):
        cases = [
            (reg_data(password2='other-Passw0rd!'), 'Пароли не совпадают'),
            (reg_data(agree=''), 'принять условия'),
            (reg_data(full_name='Иванов'), 'фамилию и имя'),
            (reg_data(password1='12345678', password2='12345678'), 'только из цифр'),
        ]
        for data, text in cases:
            with self.subTest(text=text):
                resp = self.client.post(reverse('register'), data)
                self.assertEqual(resp.status_code, 200)
                self.assertContains(resp, text)
        self.assertFalse(User.objects.exists())

    def test_duplicate_email_and_student_id(self):
        self.client.post(reverse('register'), reg_data())
        self.client.logout()
        resp = self.client.post(reverse('register'), reg_data(email='other@muiv.ru'))
        self.assertContains(resp, 'номер уже используется')
        resp = self.client.post(reverse('register'), reg_data(student_id='X-1'))
        self.assertContains(resp, 'уже зарегистрирован')

    def test_pages_render(self):
        for name in ('register', 'login', 'password_reset'):
            with self.subTest(page=name):
                self.assertEqual(self.client.get(reverse(name)).status_code, 200)


class LoginLogoutTest(TestCase):
    def setUp(self):
        self.user = User.objects.create_user(username='u', email='u@muiv.ru', password=PASSWORD,
                                             first_name='Анна', last_name='Петрова')

    def test_login_by_email_and_logout(self):
        resp = self.client.post(reverse('login'), {'username': 'u@muiv.ru', 'password': PASSWORD})
        self.assertRedirects(resp, reverse('home'))
        self.assertContains(self.client.get(reverse('home')), 'Анна')
        self.client.post(reverse('logout'))
        self.assertNotIn('_auth_user_id', self.client.session)
        self.assertEqual(
            list(AuditLog.objects.filter(user=self.user).values_list('action', flat=True).order_by('id')),
            ['login', 'logout'],
        )

    def test_wrong_password(self):
        resp = self.client.post(reverse('login'), {'username': 'u@muiv.ru', 'password': 'nope'})
        self.assertContains(resp, 'Неверная почта или пароль')

    def test_password_reset_sends_email(self):
        self.client.post(reverse('password_reset'), {'email': 'u@muiv.ru'})
        self.assertEqual(len(mail.outbox), 1)
        self.assertIn('/accounts/password-reset/', mail.outbox[0].body)

    def test_profile_requires_login_and_saves(self):
        self.assertEqual(self.client.get(reverse('profile')).status_code, 302)
        self.client.force_login(self.user)
        resp = self.client.post(reverse('profile'), {
            'last_name': 'Петрова', 'first_name': 'Анна', 'patronymic': '', 'institute': '',
            'font_scale': 150, 'high_contrast': 'on', 'sign_by_default': 'on',
        })
        self.assertRedirects(resp, reverse('profile'))
        self.user.refresh_from_db()
        self.assertEqual(self.user.font_scale, 150)
        self.assertTrue(self.user.high_contrast)
        self.assertFalse(self.user.subtitles_by_default)


class RolesTest(TestCase):
    @classmethod
    def setUpTestData(cls):
        call_command('seed_demo', stdout=StringIO())

    def test_staff_flags_follow_role(self):
        admin = User.objects.get(email='admin@muiv.ru')
        moderator = User.objects.get(email='moderator@muiv.ru')
        teacher = User.objects.get(email='petrov@muiv.ru')
        self.assertTrue(admin.is_superuser and admin.is_staff)
        self.assertTrue(moderator.is_staff and not moderator.is_superuser)
        self.assertTrue(moderator.groups.filter(name=MODERATORS_GROUP).exists())
        self.assertTrue(moderator.has_perm('ai.change_signtrack'))
        self.assertFalse(moderator.has_perm('accounts.change_user'))
        self.assertFalse(teacher.is_staff)

    def test_role_change_revokes_access(self):
        moderator = User.objects.get(email='moderator@muiv.ru')
        moderator.role = User.Role.STUDENT
        moderator.save()
        moderator = User.objects.get(pk=moderator.pk)
        self.assertFalse(moderator.is_staff)
        self.assertFalse(moderator.groups.exists())

    def test_createsuperuser_gets_admin_role(self):
        user = User.objects.create_superuser(username='root', email='root@muiv.ru', password=PASSWORD)
        self.assertEqual(user.role, User.Role.ADMIN)
        self.assertTrue(user.is_superuser)

    def test_mixins(self):
        class TeacherView(TeacherRequiredMixin, View):
            def get(self, request):
                from django.http import HttpResponse
                return HttpResponse('ok')

        class ModeratorView(ModeratorRequiredMixin, TeacherView):
            pass

        from django.contrib.auth.models import AnonymousUser
        from django.core.exceptions import PermissionDenied

        rf = RequestFactory()

        def call(view, user):
            request = rf.get('/x/')
            request.user = user
            return view.as_view()(request)

        self.assertEqual(call(TeacherView, AnonymousUser()).status_code, 302)
        self.assertEqual(call(TeacherView, User.objects.get(email='petrov@muiv.ru')).status_code, 200)
        self.assertEqual(call(TeacherView, User.objects.get(email='admin@muiv.ru')).status_code, 200)
        with self.assertRaises(PermissionDenied):
            call(TeacherView, User.objects.get(email='student1@muiv.ru'))
        with self.assertRaises(PermissionDenied):
            call(ModeratorView, User.objects.get(email='petrov@muiv.ru'))
        self.assertEqual(call(ModeratorView, User.objects.get(email='moderator@muiv.ru')).status_code, 200)

    def test_group_exists(self):
        self.assertTrue(Group.objects.filter(name=MODERATORS_GROUP).exists())
