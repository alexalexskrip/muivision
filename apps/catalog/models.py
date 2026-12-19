"""Каталог: институты, категории, теги, курсы, уроки."""

from django.conf import settings
from django.db import models


class Institute(models.Model):
    """Институт / факультет университета (таблица institutes)."""

    name = models.CharField('название', max_length=255, unique=True)

    class Meta:
        db_table = 'institutes'
        ordering = ['name']
        verbose_name = 'институт'
        verbose_name_plural = 'институты'

    def __str__(self):
        return self.name


class Category(models.Model):
    """Категория (направление): Экономика, Право, IT, История… (таблица categories)."""

    name = models.CharField('название', max_length=100, unique=True)
    slug = models.SlugField('адрес', max_length=100, unique=True)
    icon = models.CharField('иконка', max_length=32, blank=True,
                            help_text='Имя иконки для бокового меню')
    order = models.PositiveSmallIntegerField('порядок', default=0)

    class Meta:
        db_table = 'categories'
        ordering = ['order', 'name']
        verbose_name = 'категория'
        verbose_name_plural = 'категории'

    def __str__(self):
        return self.name


class Tag(models.Model):
    """Тег для видео."""

    name = models.CharField('тег', max_length=50, unique=True)

    class Meta:
        db_table = 'tags'
        ordering = ['name']
        verbose_name = 'тег'
        verbose_name_plural = 'теги'

    def __str__(self):
        return self.name


class Course(models.Model):
    """Курс / дисциплина (таблица courses)."""

    class Status(models.TextChoices):
        ACTIVE = 'active', 'Активен'
        ARCHIVE = 'archive', 'В архиве'

    title = models.CharField('название', max_length=255)
    description = models.TextField('описание', blank=True)
    teacher = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT,
        related_name='courses', verbose_name='преподаватель',
        limit_choices_to={'role__in': ['teacher', 'admin']},
    )
    institute = models.ForeignKey(
        Institute, on_delete=models.PROTECT, related_name='courses', verbose_name='институт',
    )
    status = models.CharField('статус', max_length=10, choices=Status.choices, default=Status.ACTIVE)
    categories = models.ManyToManyField(
        Category, through='CourseCategory', related_name='courses',
        blank=True, verbose_name='категории',
    )
    created_at = models.DateTimeField('создан', auto_now_add=True)

    class Meta:
        db_table = 'courses'
        ordering = ['title']
        verbose_name = 'курс'
        verbose_name_plural = 'курсы'
        indexes = [models.Index(fields=['status'], name='idx_courses_status')]

    def __str__(self):
        return self.title


class CourseCategory(models.Model):
    """Связь курс — категория (таблица course_categories)."""

    course = models.ForeignKey(Course, on_delete=models.CASCADE)
    category = models.ForeignKey(Category, on_delete=models.CASCADE)

    class Meta:
        db_table = 'course_categories'
        constraints = [
            models.UniqueConstraint(fields=['course', 'category'], name='uq_course_category'),
        ]
        verbose_name = 'категория курса'
        verbose_name_plural = 'категории курсов'

    def __str__(self):
        return f'{self.course} — {self.category}'


class Lesson(models.Model):
    """Урок курса (таблица lessons)."""

    course = models.ForeignKey(Course, on_delete=models.CASCADE, related_name='lessons', verbose_name='курс')
    title = models.CharField('название', max_length=255)
    description = models.TextField('описание', blank=True)
    order_num = models.PositiveIntegerField('порядковый номер', default=1)

    class Meta:
        db_table = 'lessons'
        ordering = ['course', 'order_num']
        verbose_name = 'урок'
        verbose_name_plural = 'уроки'
        constraints = [
            models.UniqueConstraint(fields=['course', 'order_num'], name='uq_lesson_order'),
        ]

    def __str__(self):
        return f'{self.order_num}. {self.title}'
