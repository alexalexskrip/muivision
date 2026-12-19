"""Кабинет преподавателя: свои курсы и уроки (таблицы courses и lessons)."""

from django import forms
from django.contrib import messages
from django.db import transaction
from django.db.models import Count, Max, Q
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.views.decorators.http import require_POST

from apps.accounts.models import AuditLog
from apps.accounts.permissions import role_required

from .models import Category, Course, Institute, Lesson

teacher_required = role_required('teacher', 'admin')


class CourseForm(forms.ModelForm):
    categories = forms.ModelMultipleChoiceField(
        label='Категории', queryset=Category.objects.all(), required=False,
        widget=forms.CheckboxSelectMultiple, help_text='В каких разделах каталога показывать курс',
    )

    class Meta:
        model = Course
        fields = ['title', 'description', 'institute', 'categories', 'status']
        widgets = {'description': forms.Textarea(attrs={'rows': 4})}

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields['institute'].queryset = Institute.objects.all()
        self.fields['institute'].empty_label = '— выберите институт —'
        for name, field in self.fields.items():
            if not isinstance(field.widget, (forms.CheckboxSelectMultiple, forms.CheckboxInput)):
                field.widget.attrs.setdefault('class', 'field__input')


class LessonForm(forms.ModelForm):
    class Meta:
        model = Lesson
        fields = ['title', 'description']
        widgets = {'description': forms.Textarea(attrs={'rows': 3})}

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        for field in self.fields.values():
            field.widget.attrs.setdefault('class', 'field__input')


def own_courses(user):
    qs = Course.objects.select_related('institute')
    return qs if user.role == 'admin' else qs.filter(teacher=user)


def get_own_course(user, pk):
    return get_object_or_404(own_courses(user), pk=pk)


@teacher_required
def courses(request):
    qs = own_courses(request.user).annotate(
        lesson_count=Count('lessons', distinct=True),
        video_count=Count('lessons__videos', distinct=True),
        published_count=Count('lessons__videos', distinct=True, filter=Q(
            lessons__videos__is_published=True, lessons__videos__moderation_status='approved',
            lessons__videos__status='ready')),
        subscriber_count=Count('subscribers', distinct=True),
    ).order_by('status', 'title')
    return render(request, 'studio/courses.html', {'courses': qs})


@teacher_required
def course_create(request):
    form = CourseForm(request.POST or None)
    if request.method == 'POST' and form.is_valid():
        course = form.save(commit=False)
        course.teacher = request.user
        course.save()
        form.save_m2m()
        AuditLog.log(request.user, 'course_create', course, request, title=course.title)
        messages.success(request, f'Курс «{course.title}» создан. Добавьте уроки.')
        return redirect('studio_course', pk=course.pk)
    return render(request, 'studio/course_form.html', {'form': form})


@teacher_required
def course_detail(request, pk):
    """Курс: свойства и уроки с прикреплёнными видео."""
    course = get_own_course(request.user, pk)
    form = CourseForm(request.POST or None, instance=course, prefix='course')
    if request.method == 'POST' and form.is_valid():
        form.save()
        AuditLog.log(request.user, 'course_edit', course, request, fields=form.changed_data)
        messages.success(request, 'Курс сохранён.')
        return redirect('studio_course', pk=course.pk)
    lessons = course.lessons.prefetch_related('videos').order_by('order_num')
    return render(request, 'studio/course_detail.html', {
        'course': course, 'form': form, 'lessons': lessons,
        'lesson_form': LessonForm(prefix='lesson'),
        'subscriber_count': course.subscribers.count(),
    })


@teacher_required
@require_POST
def course_delete(request, pk):
    course = get_own_course(request.user, pk)
    if Lesson.objects.filter(course=course, videos__isnull=False).exists():
        messages.error(request, 'В курсе есть видео. Перенесите или удалите их, либо переведите курс в архив.')
        return redirect('studio_course', pk=course.pk)
    title = course.title
    AuditLog.log(request.user, 'course_delete', course, request, title=title)
    course.delete()
    messages.success(request, f'Курс «{title}» удалён.')
    return redirect('studio_courses')


@teacher_required
@require_POST
def lesson_add(request, pk):
    course = get_own_course(request.user, pk)
    form = LessonForm(request.POST, prefix='lesson')
    if form.is_valid():
        lesson = form.save(commit=False)
        lesson.course = course
        lesson.order_num = (course.lessons.aggregate(m=Max('order_num'))['m'] or 0) + 1
        lesson.save()
        AuditLog.log(request.user, 'lesson_create', lesson, request, title=lesson.title)
        messages.success(request, f'Урок {lesson.order_num} «{lesson.title}» добавлен.')
    else:
        messages.error(request, 'Укажите название урока.')
    return redirect(f'{course_url(course)}#lessons')


def course_url(course):
    return reverse('studio_course', args=[course.pk])


def _get_own_lesson(user, pk):
    lesson = get_object_or_404(Lesson.objects.select_related('course'), pk=pk)
    get_own_course(user, lesson.course_id)
    return lesson


@teacher_required
def lesson_edit(request, pk):
    lesson = _get_own_lesson(request.user, pk)
    form = LessonForm(request.POST or None, instance=lesson)
    if request.method == 'POST' and form.is_valid():
        form.save()
        AuditLog.log(request.user, 'lesson_edit', lesson, request, fields=form.changed_data)
        messages.success(request, 'Урок сохранён.')
        return redirect('studio_course', pk=lesson.course_id)
    return render(request, 'studio/lesson_form.html', {'form': form, 'lesson': lesson, 'course': lesson.course})


@teacher_required
@require_POST
@transaction.atomic
def lesson_delete(request, pk):
    lesson = _get_own_lesson(request.user, pk)
    course = lesson.course
    detached = lesson.videos.count()
    AuditLog.log(request.user, 'lesson_delete', lesson, request, title=lesson.title, detached_videos=detached)
    lesson.delete()
    _renumber(course)
    msg = f'Урок «{lesson.title}» удалён.'
    if detached:
        msg += f' Видео урока ({detached}) остались в «Моих видео» без привязки к курсу.'
    messages.success(request, msg)
    return redirect('studio_course', pk=course.pk)


@teacher_required
@require_POST
@transaction.atomic
def lesson_move(request, pk):
    """Сдвинуть урок вверх или вниз (порядковые номера уникальны в курсе — меняем через временный)."""
    lesson = _get_own_lesson(request.user, pk)
    step = -1 if request.POST.get('dir') == 'up' else 1
    siblings = list(lesson.course.lessons.order_by('order_num'))
    i = siblings.index(lesson)
    j = i + step
    if 0 <= j < len(siblings):
        siblings[i], siblings[j] = siblings[j], siblings[i]
        _renumber(lesson.course, siblings)
    return redirect(f'{course_url(lesson.course)}#lesson-{lesson.pk}')


def _renumber(course, ordered=None):
    ordered = ordered if ordered is not None else list(course.lessons.order_by('order_num'))
    top = (course.lessons.aggregate(m=Max('order_num'))['m'] or 0) + len(ordered) + 1
    for k, les in enumerate(ordered):          # сначала уводим номера за пределы, чтобы не нарушить уникальность
        Lesson.objects.filter(pk=les.pk).update(order_num=top + k)
    for k, les in enumerate(ordered, start=1):
        Lesson.objects.filter(pk=les.pk).update(order_num=k)
