"""Guard against false positives in inflected and mixed technical speech."""
from pathlib import Path
from types import SimpleNamespace

import pytest

from live_subtitles.translation.hy_mt import HyTranslator
from live_subtitles.translation.inflection import inflections
from live_subtitles.translation.terminology import (
    HINT_BUDGET, MAX_HINTS, LessonContext, Plan, Terminology, read,
)

VOCAB = Path(__file__).resolve().parents[1] / "resources/terminology.json"


@pytest.fixture(scope="module")
def index():
    return Terminology(read(VOCAB))


@pytest.mark.parametrize("form", [
    "первичный ключ", "первичного ключа", "первичному ключу", "первичным ключом",
    "первичные ключи", "первичных ключей", "первичными ключами", "ПЕРВИЧНЫХ КЛЮЧАХ",
    "первичном ключе", "первичным ключам",
])
def test_agreed_forms_and_original_spelling(index, form):
    assert index.plan(f"«{form}»?").hints == ((form, "主键"),)
    assert form.casefold() in index.phrases


@pytest.mark.parametrize("text", [
    "первичных ключа", "первичный. Ключ", "первичными ключ", "первичные ключевой",
    "первичный_ключ", "ключ", "Ключ от двери", "Купим билет на представление.",
    "Функциональные особенности питона", "Месяц информационных технологий и функциональность.",
    "В процессе беседы", "количество ресурсов", "запрос в деканат", "соединение двух труб",
    "Поток студентов в аудитории", "На каком поле будет матч?", "отношение к делу",
    "Пожалуйста, развяжите узел", "оператор перезвонит", "Запись на консультацию",
    "Сыграем в шахматы по таблице умножения", "клиент банка", "Я видел питона в зоопарке.",
    "Весной съездим на остров Ява", "Кто такой Джейсон?", "Что такое ТиПи?", "максис",
    "эс ку", "электронная", "повторите foo_bar 1.03 >= 1.2", "это таблица.",
])
def test_ambiguous_incomplete_and_mismatched_forms_are_left_alone(index, text):
    assert index.plan(text) == Plan(text)


@pytest.mark.parametrize("source,target", [
    ("составным ключом", "复合键"), ("со внешними ключами", "外键"),
    ("три первичных ключа", "主键"), ("2 рабочих потока", "工作线程"),
    ("динамической загрузки классов", "动态类加载"), ("реестре RMI", "RMI 注册表"),
    ("первой нормальной форме", "第一范式"), ("третьей нормальной форме", "第三范式"),
    ("родительской таблицей", "父表"), ("удаленного объекта", "远程对象"),
    ("удалённого объекта", "远程对象"), ("о веб‑службах", "Web 服务"),
    ("в байтовом потоке", "字节流"), ("у потока сообщений", "消息流"),
    ("для денежного потока", "现金流"), ("пулом потоков", "线程池"),
    ("на прикладном уровне", "应用层"), ("транспортным уровнем", "传输层"),
    ("с файлом в выходном потоке", "输出流"), ("синхронизация общей памяти", "共享内存"),
    ("строка с первичным ключом", "主键"), ("с правым внешним соединением", "右外连接"),
])
def test_governed_tail_and_no_overlapping_fragments(index, source, target):
    assert list(dict(index.plan(source).hints).values()) == [target]


@pytest.mark.parametrize("source,expected", [
    ("на май эс ку эль", "на MySQL"), ("на эс ку эль лайт", "на SQLite"),
    ("Формат джейсон", "Формат JSON"), ("Проект на Джаве.", "Проект на Java."),
    ("Нужен джи ар пи си", "Нужен gRPC"), ("Пример GRPC", "Пример gRPC"),
    ("Используем ти си пи ай пи", "Используем TCP/IP"), ("запросы в постгресе", "запросы в PostgreSQL"),
    ("Установите питон 3.10, x_3 >= 5", "Установите Python 3.10, x_3 >= 5"),
    ("С функциями питона", "С функциями Python"),
    ("Проверим язык джава-скрипт", "Проверим язык JavaScript"),
])
def test_canonical_names_only_in_translation_copy(index, source, expected):
    assert index.plan(source).source == expected


def test_guarded_term_only_in_current_source_and_does_not_leak(index):
    original = "Какие поля нужны?"
    assert not index.plan(original).hints
    assert index.plan(original, previous="Запрос SQL к таблице").hints == (("поля", "字段"),)
    context = LessonContext(course="Программирование", chapter="таблица",
                            slide_text="price > 25", keywords=("id", "SELECT"))
    plan = index.plan(original, lesson=context)
    assert plan.source == original and plan.hints == (("поля", "字段"),)
    assert not index.plan("Какое поле на матче?", lesson=context).hints
    assert not index.plan("И что дальше?", lesson=context).hints
    assert not index.plan(original).hints


@pytest.mark.parametrize("entry,spoken", [
    ("расчёт вклада", "расчет вклада"),
    ("расчет вклада", "РАСЧЁТ ВКЛАДА"),
])
def test_user_glossary_folds_yo_but_preserves_source_spelling(entry, spoken):
    for vocab in (Terminology({entry: "存款计算"}), Terminology(read(VOCAB), {entry: "存款计算"})):
        assert vocab.plan(spoken) == Plan(spoken, ((spoken, "存款计算"),))
        assert not vocab.plan("пере" + spoken).hints


def test_explicit_user_spellings_win_and_ambiguous_fallback_abstains():
    vocab = Terminology({"все": "所有人", "всё": "一切", "всё ещё": "仍然", "все еще": "还是"})
    assert vocab.plan("Все и всё").hints == (("Все", "所有人"), ("всё", "一切"))
    assert vocab.plan("ВСЁ ЕЩЁ").hints == (("ВСЁ ЕЩЁ", "仍然"),)
    assert not vocab.plan("всё еще").hints


def test_user_extensions_win_equal_conflicts_and_budget_is_bounded():
    vocab = Terminology(read(VOCAB), {" Первичный ключ ": "主关键字", "C++": "C++语言"})
    plan = vocab.plan("Первичный ключ и C++")
    assert plan.hints == (("Первичный ключ", "主关键字"), ("C++", "C++语言"))
    extra = {f"id{i}": "样本" * 19 for i in range(30)}
    plan = Terminology(extra).plan(" ".join(extra))
    assert 1 < len(plan.hints) <= MAX_HINTS
    assert sum(len(k) + len(v) + 6 for k, v in plan.hints) <= HINT_BUDGET
    assert not Terminology(extra).plan("myid5").hints


@pytest.mark.parametrize("entry", [
    {"subjects": {}}, {"version": 2, "subjects": {"sql": []}, "contexts": {}},
    {"version": 1, "subjects": {"foo": [{"ru": "a", "zh": "b", "when": "missing"}]}, "contexts": {}},
    {"version": 1, "subjects": {"foo": [{"ru": "a", "zh": "b", "head": True}]}, "contexts": {}},
    {"version": 1, "subjects": {"foo": [{"ru": "a", "zh": "b", "head": 1}]}, "contexts": {}},
    {"version": 1, "subjects": {"foo": [{"ru": "x", "zh": "y", "spoken": ["z"]}]}, "contexts": {}},
    {"version": 1, "subjects": {"f": [None]}, "contexts": {}},
    {"version": 1, "subjects": {"f": []}, "contexts": {"x": {"near": ["*"]}}},
    {"version": 1, "subjects": {"f": []}, "contexts": {"x": {"near": "bad"}}},
])
def test_malformed_resource_fails_closed(entry):
    with pytest.raises(ValueError, match="terminology"):
        Terminology(entry)


def test_declension_does_not_guess():
    with pytest.raises(ValueError, match="agreement"):
        list(inflections("первичная ключ", 2))
    with pytest.raises(ValueError, match="head"):
        list(inflections("foo bar", 2))


def test_prompt_contains_relevant_terms_only_and_raw_size_is_measured(monkeypatch):
    model = HyTranslator(VOCAB, VOCAB, glossary=VOCAB)
    monkeypatch.setattr(model, "prepare", lambda: 0.)
    prompts = []
    monkeypatch.setattr(model, "_complete", lambda p, s: (
        prompts.append(p["messages"][0]["content"]) or "主键", "stop"))
    model.runtime = SimpleNamespace(device="Vulkan0", accelerated=True)
    source = "первичного ключа в май эс ку эль"
    try:
        model.translate(source)
        assert model.last_metrics.input_characters == len(source)
        assert "первичного ключа 翻译成 主键" in prompts[0]
        assert prompts[0].endswith("первичного ключа в MySQL")
        assert "外键" not in prompts[0] and "数据库管理系统" not in prompts[0]
    finally:
        model.close()


def test_background_uses_original_word_count_when_spoken_name_expands(monkeypatch):
    from live_subtitles.pipeline.unified import UnifiedPipeline
    from live_subtitles.realtime.segment_processor import SegmentProcessor

    pipeline = UnifiedPipeline()
    model = pipeline.translator = HyTranslator(VOCAB, VOCAB, glossary=VOCAB)
    worker = SegmentProcessor(pipeline, smart_segments=True)
    prior = "Покажите журнал транзакций."
    worker._previous = (2, 5., prior)
    source = "Он использует протобуф для передачи данных между двумя серверами по локальной сети."
    prompts = []
    monkeypatch.setattr(model, "prepare", lambda: 0.)
    monkeypatch.setattr(model, "_complete", lambda p, s: (
        prompts.append(p["messages"][0]["content"]) or "测试", "stop"))
    try:
        previous = worker._context(3, source, 5.5)
        assert previous == prior and len(source.split()) == 12
        model.translate(source, previous=previous)
        assert prompts[0].startswith("【背景信息】\n" + prior + "\n")
        assert prompts[0].endswith(source.replace("протобуф", "Protocol Buffers"))
        assert "локальной сети 翻译成 局域网" in prompts[0]
    finally:
        pipeline.close()


@pytest.mark.parametrize("change", ["terms", "lesson", "backend", "cpu", "midflight"])
def test_speculation_cannot_cross_profile_or_backend_change(change, monkeypatch):
    from live_subtitles.pipeline.unified import UnifiedPipeline
    from live_subtitles.realtime.confirmed_speech import ConfirmedSpeech
    from live_subtitles.realtime.segment_processor import QueuedSegment, SegmentProcessor

    pipeline = UnifiedPipeline()
    model = pipeline.translator = HyTranslator(VOCAB, VOCAB, glossary=VOCAB)
    model.runtime = SimpleNamespace(device="Vulkan0", accelerated=True)

    def translate(source, *, speculative=False, **kwargs):
        if speculative and change == "midflight":
            model.lesson = LessonContext(keywords=("new",))
        return ("草稿" if speculative else "正确"), SimpleNamespace(translation_seconds=.1)

    monkeypatch.setattr(pipeline, "translate_text", translate)
    worker = SegmentProcessor(pipeline, smart_segments=True)
    try:
        worker._pretranslate(1, "поле", 1.)
        if change == "terms":
            model.terminology = Terminology({"поле": "字段"})
        elif change == "lesson":
            model.lesson = LessonContext(chapter="таблица")
        elif change == "backend":
            model.model_load_count += 1
        elif change == "cpu":
            model.runtime = None
        cue = ConfirmedSpeech(0, 16000, 1., 2., False, "поле", .15)
        answer = worker._process(QueuedSegment(1, cue, 2., 2.))
        assert answer.chinese_text == "正确"
        assert worker.metrics().pretranslation_hits == 0
    finally:
        pipeline.close()


def test_spoken_alias_does_not_rename_code_or_paths(index):
    original = r"Файл C:\джейсон\lib и server.джейсон(), проект.Джаве, api.джейсон"
    assert index.plan(original).source == original


def test_larger_valid_overlap_and_explicit_priority():
    index = Terminology({"база": "基地", "база данных": "数据库"})
    assert index.plan("база данных").hints == (("база данных", "数据库"),)
    entries = {"version": 1, "contexts": {}, "subjects": {"db": [
        {"ru": "ключ", "zh": "a"}, {"ru": "ключ", "zh": "b", "priority": 5},
    ]}}
    assert Terminology(entries).plan("ключ").hints == (("ключ", "b"),)


@pytest.mark.parametrize("utterance", ["В нём повторите чтение.", "Он завершится позже.",
                                        "Каждый из них получает запрос.", "Из него читают данные."])
def test_short_reference_uses_only_confirmed_technical_background(utterance):
    from live_subtitles.pipeline.unified import UnifiedPipeline
    from live_subtitles.realtime.segment_processor import SegmentProcessor

    pipeline = UnifiedPipeline()
    model = pipeline.translator = HyTranslator(VOCAB, VOCAB, glossary=VOCAB)
    worker = SegmentProcessor(pipeline, smart_segments=True)
    try:
        prior = "Покажите журнал транзакций."
        worker._previous = (2, 5., prior)
        assert worker._context(3, utterance, 5.5) == prior
        assert not worker._context(3, utterance, 14.)
        assert not worker._context(4, utterance, 5.5)
        assert not worker._context(3, "Укажите точку с запятой.", 6.)
        prompt = model._prompt(utterance, prior, {})
        assert prompt.startswith("【背景信息】\n" + prior + "\n\n请结合背景信息")
        assert prompt.endswith("【待翻译文本】\n" + utterance)
        worker._previous = (2, 5., "Завтра лекция.")
        assert not worker._context(3, utterance, 6.)
        assert not model.uses_background(utterance, prior * 20)
        assert not model.uses_background(utterance + " ещё" * 20, prior)
    finally:
        pipeline.close()


def test_follow_up_question_is_separated_from_its_referent():
    prior = "Сколько соединений нам нужно?"
    question = "Когда их закрывать?"
    model = HyTranslator(VOCAB, VOCAB, glossary=VOCAB)
    try:
        prompt = model._prompt(question, prior, {"соединение": "连接"})
        background, body = prompt.split("【待翻译文本】\n")
        assert background.startswith("【背景信息】\n" + prior)
        assert "连接" in background and body == question
        assert "【背景信息】" not in model._prompt(question, "", {})
        assert "【背景信息】" not in model._prompt("Как дела?", "Начинаем.", {})
    finally:
        model.close()
