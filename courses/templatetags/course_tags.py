from django import template

register = template.Library()


@register.simple_tag(takes_context=True)
def query_replace(context, **kwargs):
    """Возвращает текущую строку запроса с заменёнными параметрами (для пагинации с фильтрами)."""
    params = context['request'].GET.copy()
    for key, value in kwargs.items():
        params[key] = value
    return params.urlencode()


@register.filter
def stars(value):
    if value is None:
        return '—'
    return f'{value:.1f}'


@register.filter
def hours(duration):
    """timedelta → часы с одним знаком после запятой."""
    if duration is None:
        return '—'
    return f'{duration.total_seconds() / 3600:.1f}'
