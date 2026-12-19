from django.contrib import admin

from .models import Category, Course, CourseCategory, Institute, Lesson, Tag


@admin.register(Institute)
class InstituteAdmin(admin.ModelAdmin):
    search_fields = ('name',)


@admin.register(Category)
class CategoryAdmin(admin.ModelAdmin):
    list_display = ('name', 'slug', 'order')
    list_editable = ('order',)
    prepopulated_fields = {'slug': ('name',)}


@admin.register(Tag)
class TagAdmin(admin.ModelAdmin):
    search_fields = ('name',)


class CourseCategoryInline(admin.TabularInline):
    model = CourseCategory
    extra = 1


class LessonInline(admin.TabularInline):
    model = Lesson
    extra = 1
    fields = ('order_num', 'title', 'description')


@admin.register(Course)
class CourseAdmin(admin.ModelAdmin):
    list_display = ('title', 'teacher', 'institute', 'status')
    list_filter = ('status', 'institute', 'categories')
    search_fields = ('title', 'description')
    autocomplete_fields = ('institute',)
    inlines = [CourseCategoryInline, LessonInline]


@admin.register(Lesson)
class LessonAdmin(admin.ModelAdmin):
    list_display = ('title', 'course', 'order_num')
    list_filter = ('course',)
    search_fields = ('title',)
