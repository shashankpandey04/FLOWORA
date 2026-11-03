from django import template


register = template.Library()


@register.filter
def get_item(dictionary, key):
    if not dictionary:
        return ""

    return dictionary.get(key, "")

@register.filter
def split_values(value):

    if not value:
        return []

    return [
        item.strip()
        for item in value.split(",")
        if item.strip()
    ]