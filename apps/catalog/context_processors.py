from .models import Category, Institute


def sidebar(request):
    """Категории и институты для бокового меню на всех страницах."""
    return {
        'sidebar_categories': Category.objects.all(),
        'sidebar_institutes': Institute.objects.all(),
    }
