from pathlib import Path

from django import forms
from django.conf import settings
from django.template.defaultfilters import filesizeformat

from apps.catalog.models import Category, Lesson, Tag

from .models import UploadSession, Video


def lessons_for(user):
    qs = Lesson.objects.select_related('course').order_by('course__title', 'order_num')
    return qs if user.role == 'admin' else qs.filter(course__teacher=user)


class LessonChoiceField(forms.ModelChoiceField):
    def label_from_instance(self, lesson):
        return f'{lesson.course.title} → {lesson.order_num}. {lesson.title}'


class VideoMetaForm(forms.ModelForm):
    """Общие поля загрузки и редактирования."""

    lesson = LessonChoiceField(queryset=Lesson.objects.none(), required=False, label='Урок курса',
                               empty_label='— не относится к курсу (мероприятие, объявление) —')
    tags_text = forms.CharField(label='Теги', required=False, max_length=255,
                                help_text='Через запятую: лекция, семинар, экзамен')
    publish = forms.BooleanField(
        label='Опубликовать после обработки и проверки модератором', required=False, initial=True,
    )

    class Meta:
        model = Video
        fields = ['title', 'description', 'lesson', 'category', 'speech_language', 'ai_mode']
        widgets = {
            'description': forms.Textarea(attrs={'rows': 4}),
            'ai_mode': forms.RadioSelect,
        }
        help_texts = {
            'category': 'Если видео относится к курсу, категория берётся из курса',
        }

    def __init__(self, *args, user, **kwargs):
        super().__init__(*args, **kwargs)
        self.user = user
        self.fields['lesson'].queryset = lessons_for(user)
        self.fields['category'].queryset = Category.objects.all()
        self.fields['category'].empty_label = '— без категории —'
        self.fields['speech_language'].required = False  # не указан — русский
        if self.instance.pk:
            self.fields['tags_text'].initial = ', '.join(self.instance.tags.values_list('name', flat=True))
            self.fields['publish'].initial = self.instance.is_published
        for name, field in self.fields.items():
            if not isinstance(field.widget, (forms.CheckboxInput, forms.RadioSelect)):
                field.widget.attrs.setdefault('class', 'field__input')

    def clean_speech_language(self):
        return self.cleaned_data.get('speech_language') or 'ru'

    def clean_tags_text(self):
        names = {t.strip().lower()[:50] for t in self.cleaned_data['tags_text'].split(',') if t.strip()}
        if len(names) > 10:
            raise forms.ValidationError('Не больше 10 тегов.')
        return sorted(names)

    def save_tags(self, video):
        video.tags.set([Tag.objects.get_or_create(name=n)[0] for n in self.cleaned_data['tags_text']])


class VideoUploadForm(VideoMetaForm):
    """Загрузка: либо файл в форме (без JS), либо upload_id завершённой загрузки по частям."""

    file = forms.FileField(label='Видеофайл', required=False,
                           widget=forms.ClearableFileInput(attrs={'accept': 'video/*,.mkv,.avi,.mov'}))
    upload_id = forms.UUIDField(required=False, widget=forms.HiddenInput)

    def clean_file(self):
        f = self.cleaned_data.get('file')
        if f:
            validate_video_name_and_size(f.name, f.size)
        return f

    def clean(self):
        cleaned = super().clean()
        upload_id, f = cleaned.get('upload_id'), cleaned.get('file')
        if upload_id:
            session = UploadSession.objects.filter(pk=upload_id, user=self.user).first()
            if session is None or not session.is_complete:
                raise forms.ValidationError('Загрузка файла не завершена. Дождитесь 100 % или выберите файл заново.')
            cleaned['session'] = session
        elif not f and 'file' not in self.errors:
            self.add_error('file', 'Выберите видеофайл.')
        return cleaned


class VideoEditForm(VideoMetaForm):
    signer_file = forms.FileField(
        label='Видео с сурдопереводчиком', required=False,
        help_text='Только для ручного режима: готовая запись переводчика той же длительности',
    )

    class Meta(VideoMetaForm.Meta):
        fields = VideoMetaForm.Meta.fields

    def clean_signer_file(self):
        f = self.cleaned_data.get('signer_file')
        if f:
            validate_video_name_and_size(f.name, f.size)
        return f

    def clean(self):
        cleaned = super().clean()
        if cleaned.get('ai_mode') == Video.AIMode.MANUAL and not (cleaned.get('signer_file') or self.instance.signer_file):
            self.add_error('signer_file', 'Для ручного режима загрузите видео с сурдопереводчиком.')
        return cleaned


def validate_video_name_and_size(name: str, size: int):
    ext = Path(name).suffix.lower().lstrip('.')
    allowed = settings.VIDEO_ALLOWED_EXTENSIONS
    if ext not in allowed:
        raise forms.ValidationError(
            'Формат .%(ext)s не поддерживается. Допустимы: %(allowed)s.',
            params={'ext': ext or '?', 'allowed': ', '.join(e.upper() for e in allowed)},
        )
    if size > settings.VIDEO_MAX_UPLOAD_SIZE:
        raise forms.ValidationError('Файл больше %s.' % filesizeformat(settings.VIDEO_MAX_UPLOAD_SIZE))
    if size == 0:
        raise forms.ValidationError('Файл пустой.')
