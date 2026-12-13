"""Release version and frontend cache invalidation."""
__version__ = '1.9.2'
RELEASE_SUMMARY = 'Виправлення списку сесій на PostgreSQL'
RELEASE_HIGHLIGHTS = (
    'Сторінка сесій знову відкривається на PostgreSQL: прибрано DISTINCT над JSON-колонкою tests.class_names, для якої PostgreSQL не має оператора рівності.',
    'Класи сесій дедуплікуються в Python, а у фільтр додано назви класів розпису.',
    'Ізольована перевірка PostgreSQL тепер відкриває списки тестів і сесій з учительською сесією, щоб ловити такі регресії до розгортання.',
)
