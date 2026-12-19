from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.paginator import Paginator
from django.shortcuts import get_object_or_404, redirect
from django.views.decorators.http import require_POST
from django.views.generic import DetailView, TemplateView

from apps.videos import selectors
from apps.videos.models import Subscription, Video

from .models import Category, Course, Institute

SORTS = {
    'new': ('-published_at', 'Сначала новые'),
    'popular': ('-views_count', 'Популярные'),
    'old': ('published_at', 'Сначала старые'),
}
PAGE_SIZE = 12


def sort_and_paginate(request, qs):
    sort = request.GET.get('sort', 'new')
    if sort not in SORTS:
        sort = 'new'
    page = Paginator(qs.order_by(SORTS[sort][0], '-pk'), PAGE_SIZE).get_page(request.GET.get('page'))
    return {'page_obj': page, 'videos': page.object_list, 'sort': sort,
            'sorts': [(k, v[1]) for k, v in SORTS.items()]}


class HomeView(TemplateView):
    template_name = 'catalog/home.html'

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        # Блоки не должны повторять друг друга: каждое видео показываем на главной один раз
        shown = set()

        def take(candidates, n):
            picked = [v for v in candidates if v.pk not in shown][:n]
            shown.update(v.pk for v in picked)
            return picked

        recommended = take(selectors.recommended(self.request.user, 12), 4)
        popular = take(selectors.popular(16), 4)
        lectures = take(selectors.university_lectures(20), 4)
        ctx.update(carousel=selectors.latest(10), recommended=recommended, popular=popular, lectures=lectures)
        return ctx


class CategoryView(TemplateView):
    template_name = 'catalog/video_list.html'

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        category = get_object_or_404(Category, slug=kwargs['slug'])
        qs = selectors.base().in_category(category)
        ctx.update(sort_and_paginate(self.request, qs), heading=category.name, active_category=category.slug)
        ctx['courses'] = category.courses.filter(status=Course.Status.ACTIVE).select_related('teacher')
        return ctx


class InstituteView(TemplateView):
    template_name = 'catalog/video_list.html'

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        institute = get_object_or_404(Institute, pk=kwargs['pk'])
        qs = selectors.base().filter(lesson__course__institute=institute)
        ctx.update(sort_and_paginate(self.request, qs), heading=institute.name)
        ctx['courses'] = institute.courses.filter(status=Course.Status.ACTIVE).select_related('teacher')
        return ctx


class SearchView(TemplateView):
    template_name = 'catalog/video_list.html'

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        query = self.request.GET.get('q', '').strip()[:200]
        qs = selectors.base().search(query) if query else Video.objects.none()
        ctx.update(sort_and_paginate(self.request, qs), query=query,
                   heading=f'Результаты поиска: «{query}»' if query else 'Поиск')
        return ctx


class CourseDetailView(DetailView):
    model = Course
    template_name = 'catalog/course_detail.html'
    context_object_name = 'course'

    def get_queryset(self):
        return Course.objects.select_related('teacher', 'institute').prefetch_related('categories')

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        videos = selectors.base().filter(lesson__course=self.object).order_by('lesson__order_num', 'pk')
        by_lesson = {}
        for video in videos:
            by_lesson.setdefault(video.lesson_id, []).append(video)
        ctx['lessons'] = [(lesson, by_lesson.get(lesson.pk, [])) for lesson in self.object.lessons.all()]
        user = self.request.user
        ctx['subscribed'] = user.is_authenticated and self.object.subscribers.filter(user=user).exists()
        ctx['subscribers_count'] = self.object.subscribers.count()
        return ctx


@login_required
@require_POST
def toggle_subscription(request, pk):
    course = get_object_or_404(Course, pk=pk)
    sub, created = Subscription.objects.get_or_create(user=request.user, course=course)
    if created:
        messages.success(request, f'Вы подписались на курс «{course.title}».')
    else:
        sub.delete()
        messages.info(request, f'Подписка на курс «{course.title}» отменена.')
    return redirect('course_detail', pk=course.pk)
