"""Finite Russian forms for the curated offline glossary.

No stemming of live speech. Each declined noun is opted in by the resource.
Rows run nominative, genitive, dative, accusative, instrumental, prepositional
in the singular and then plural. Dependents after the head stay in their
governed case, e.g. «динамической загрузки классов».
"""
from __future__ import annotations

from collections.abc import Iterator


def _forms(stem: str, endings: str) -> tuple[str, ...]:
    return tuple(stem + ("" if end == "-" else end) for end in endings.split())


# Only inanimate technical senses. Do not infer the declension of unknown
# words (especially names, abbreviations or customer-supplied glossary keys).
_NOUNS: dict[str, tuple[str, tuple[str, ...]]] = {}


def _register(gender: str, words: str, trim: int, suffixes: str) -> None:
    for word in words.split():
        _NOUNS[word] = gender, _forms(word[:-trim] if trim else word, suffixes)


_register("m", """
    запрос подзапрос атрибут тип класс подкласс метод объект массив параметр интерфейс
    протокол сокет порт пакет буфер клиент монитор мьютекс семафор процессор оператор
    реестр вызов сервис шлюз экземпляр журнал код диапазон процент сервер
    откат план псевдоним конструктор пул набор лист
""", 0, "- а у - ом е ы ов ам ы ами ах")
_register("m", "поток язык загрузчик стек каталог поиск диск", 0, "- а у - ом е и ов ам и ами ах")
_register("m", "ключ", 0, "- а у - ом е и ей ам и ами ах")
_register("m", "производитель потребитель", 1, "ь я ю я ем е и ей ям ей ями ях")
_register("m", "адрес номер", 0, "- а у - ом е а ов ам а ами ах")
_register("m", "узел", 2, "ел ла лу ел лом ле лы лов лам лы лами лах")
_register("m", "уровень", 3, "ень ня ню ень нем не ни ней ням ни нями нях")
_register("m", "путь", 3, "уть ути ути уть утём ути ути утей утям ути утями утях")
_register("m", "список заголовок остаток", 2, "ок ка ку ок ком ке ки ков кам ки ками ках")
_register("f", "база форма система схема машина датаграмма",
          1, "а ы е у ой е ы - ам ы ами ах")
_register("f", "переменная", 2, "ая ой ой ую ой ой ые ых ым ые ыми ых")
_register("f", "ссылка блокировка загрузка обработка перегрузка кодировка балансировка "
               "сортировка ставка маска", 2, "ка ки ке ку кой ке ки ок кам ки ками ках")
_register("f", "точка выручка", 2, "ка ки ке ку кой ке ки ек кам ки ками ках")
_register("f", "ячейка", 3, "йка йки йке йку йкой йке йки ек йкам йки йками йках")
_register("f", "строка книга библиотека", 1, "а и е у ой е и - ам и ами ах")
_register("f", "таблица", 1, "а ы е у ей е ы - ам ы ами ах")
_register("f", "передача", 1, "а и е у ей е и - ам и ами ах")
_register("f", "очередь сеть запись зависимость память целостность стоимость модель "
               "сложность отказоустойчивость способность прибыль", 1,
          "ь и и ь ью и и ей ям и ями ях")
_register("f", """
    функция секция операция транзакция сериализация десериализация фиксация
    аннотация рефлексия технология нормализация
""", 1, "я и и ю ей и и й ям и ями ях")
_register("n", "поле", 1, "е я ю е ем е я ей ям я ями ях")
_register("n", """
    значение исключение соединение отношение представление расширение чтение
    ограничение переопределение стирание приведение связывание обеспечение
    состояние взаимодействие переключение масштабирование форматирование
""", 1, "е я ю е ем и я й ям я ями ях")
_register("n", "пространство тело", 1, "о а у о ом е а - ам а ами ах")
_register("n", "имя", 1, "я ени ени я енем ени ена ён енам ена енами енах")
_register("n", "дерево", 1, "о а у о ом е ья ьев ьям ья ьями ьях")
_register("n", "хранилище", 1, "е а у е ем е а - ам а ами ах")

_HARD = {
    "m": "ый ого ому ый ым ом",
    "f": "ая ой ой ую ой ой",
    "n": "ое ого ому ое ым ом",
}
_SOFT = {
    "m": "ий его ему ий им ем",
    "f": "яя ей ей юю ей ей",
    "n": "ее его ему ее им ем",
}


def _adjective(word: str, gender: str) -> tuple[str, ...]:
    if word == "третья":
        return _forms("трет", "ья ьей ьей ью ьей ьей ьи ьих ьим ьи ьими ьих")
    stem = word[:-2]
    if word.endswith(("чая", "щая")):
        return _forms(stem, "ая ей ей ую ей ей ие их им ие ими их")
    if word.endswith(("ий", "яя", "ее")) and stem[-1] not in "гкх":
        return _forms(stem, _SOFT[gender] + " ие их им ие ими их")
    endings = _HARD[gender] + " ые ых ым ые ыми ых"
    if stem[-1] in "гкх":
        endings = endings.replace("ы", "и")
    if word.endswith("ой") and gender == "m":
        endings = endings.replace("ый", "ой")
    return _forms(stem, endings)


def inflections(phrase: str, head: int) -> Iterator[tuple[str, bool]]:
    """Yield agreed forms and whether a counted form needs a preceding numeral."""
    tokens = phrase.split()
    if not 1 <= head <= len(tokens) or tokens[head - 1] not in _NOUNS:
        raise ValueError(f"Unknown terminology head in {phrase!r}")
    gender, noun = _NOUNS[tokens[head - 1]]
    modifiers = [_adjective(word, gender) for word in tokens[:head - 1] if len(word) > 2]
    if (len(modifiers) != head - 1 or noun[0] != tokens[head - 1]
            or any(adj[0] != word for adj, word in zip(modifiers, tokens))):
        raise ValueError(f"Invalid adjective agreement in {phrase!r}")
    tail = tokens[head:]
    for i in range(12):
        yield " ".join([*(adj[i] for adj in modifiers), noun[i], *tail]), False
    if modifiers and gender != "f":
        # два рабочих потока, три первичных ключа
        yield " ".join([*(adj[7] for adj in modifiers), noun[1], *tail]), True
