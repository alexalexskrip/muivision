"""Словарь жестов РЖЯ: просмотр и предпросмотр анимации аватара."""

from django.db.models import Q
from django.views.generic import TemplateView

from .models import Gesture


class GestureDictionaryView(TemplateView):
    template_name = 'signs/dictionary.html'

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        q = ' '.join(self.request.GET.get('word', '').split())[:100]
        qs = Gesture.objects.order_by('topic', 'gloss')
        if q:
            qs = qs.filter(Q(gloss__icontains=q) | Q(lemma__icontains=q) | Q(synonyms__icontains=q))
        groups = {}
        for g in qs.only('gloss', 'lemma', 'synonyms', 'topic', 'duration_ms', 'verified', 'animation'):
            groups.setdefault(g.topic or 'прочее', []).append(g)
        ctx.update(query=q, groups=sorted(groups.items()), total=qs.count(),
                   animations={g.gloss: g.animation for gs in groups.values() for g in gs if g.animation})
        return ctx
