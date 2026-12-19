"""Тестовые данные для разработки: `py manage.py seed_demo`.

Команду можно запускать повторно — существующие записи не дублируются.
Пароль всех тестовых пользователей — DEMO_PASSWORD ниже (только для локальной разработки).
"""

from io import StringIO

from django.contrib.auth import get_user_model
from django.core.management import call_command
from django.core.management.base import BaseCommand
from django.db import transaction

from apps.ai.models import Gesture
from apps.catalog.models import Category, Course, Institute, Lesson

DEMO_PASSWORD = 'MuivDemo-2026'

INSTITUTES = [
    'Институт информационных технологий',
    'Институт экономики и финансов',
    'Юридический институт',
    'Гуманитарный институт',
]

CATEGORIES = [
    # name, slug, icon, order
    ('Экономика', 'economics', 'chart', 1),
    ('Право', 'law', 'folder', 2),
    ('IT', 'it', 'monitor', 3),
    ('История', 'history', 'clock', 4),
]

USERS = [
    # email, username, last, first, patronymic, role, institute index, student_id
    ('admin@muiv.ru', 'admin', 'Администратор', 'Системный', '', 'admin', 0, 'A-0001'),
    ('moderator@muiv.ru', 'moderator', 'Сидорова', 'Мария', 'Игоревна', 'moderator', 0, 'S-0101'),
    ('petrov@muiv.ru', 'petrov', 'Петров', 'Иван', 'Сергеевич', 'teacher', 0, 'S-0201'),
    ('kuznetsova@muiv.ru', 'kuznetsova', 'Кузнецова', 'Анна', 'Викторовна', 'teacher', 1, 'S-0202'),
    ('student1@muiv.ru', 'student1', 'Иванов', 'Алексей', 'Павлович', 'student', 0, '2024-IT-015'),
    ('student2@muiv.ru', 'student2', 'Смирнова', 'Елена', 'Андреевна', 'student', 2, '2024-LAW-042'),
]

COURSES = [
    # title, teacher email, institute index, categories, lessons
    ('Основы программирования на Python', 'petrov@muiv.ru', 0, ['it'],
     ['Введение в Python', 'Переменные и типы данных', 'Условия и циклы', 'Функции']),
    ('Базы данных', 'petrov@muiv.ru', 0, ['it'],
     ['Реляционная модель', 'Язык SQL', 'Нормализация']),
    ('Микроэкономика', 'kuznetsova@muiv.ru', 1, ['economics'],
     ['Спрос и предложение', 'Эластичность', 'Теория фирмы']),
    ('История экономических учений', 'kuznetsova@muiv.ru', 1, ['economics', 'history'],
     ['Меркантилизм', 'Классическая школа']),
    ('Гражданское право', 'petrov@muiv.ru', 2, ['law'],
     ['Понятие гражданского права', 'Субъекты гражданского права']),
]


class Command(BaseCommand):
    help = 'Заполнить БД тестовыми данными (институты, категории, пользователи, курсы, жесты)'

    @transaction.atomic
    def handle(self, *args, **options):
        User = get_user_model()

        institutes = [Institute.objects.get_or_create(name=name)[0] for name in INSTITUTES]

        categories = {}
        for name, slug, icon, order in CATEGORIES:
            categories[slug], _ = Category.objects.update_or_create(
                slug=slug, defaults={'name': name, 'icon': icon, 'order': order},
            )

        users = {}
        for email, username, last, first, patr, role, inst, sid in USERS:
            user, created = User.objects.get_or_create(
                email=email,
                defaults={
                    'username': username, 'last_name': last, 'first_name': first,
                    'patronymic': patr, 'role': role, 'institute': institutes[inst],
                    'student_id': sid,
                },
            )
            if created:
                user.set_password(DEMO_PASSWORD)
                user.save()
            users[email] = user

        for title, teacher, inst, cats, lessons in COURSES:
            course, _ = Course.objects.get_or_create(
                title=title,
                defaults={'teacher': users[teacher], 'institute': institutes[inst],
                          'description': f'Учебный курс «{title}».'},
            )
            course.categories.set([categories[c] for c in cats])
            for num, lesson_title in enumerate(lessons, start=1):
                Lesson.objects.get_or_create(course=course, order_num=num, defaults={'title': lesson_title})

        call_command('load_gestures', stdout=StringIO())  # базовый словарь жестов РЖЯ

        self.stdout.write(self.style.SUCCESS(
            f'Готово: институтов {Institute.objects.count()}, категорий {Category.objects.count()}, '
            f'пользователей {User.objects.count()}, курсов {Course.objects.count()}, '
            f'уроков {Lesson.objects.count()}, жестов {Gesture.objects.count()}.'
        ))
