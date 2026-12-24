"""Verify release boundaries without loading the speech or translation models."""
import threading
from types import SimpleNamespace

import numpy as np
import pytest

from live_subtitles.realtime.confirmed_speech import ConfirmedSpeech
from live_subtitles.realtime.native_segments import NativeSegmenter
from live_subtitles.realtime.segment_processor import SegmentProcessor
from live_subtitles.realtime.semantic import SemanticRules
from live_subtitles.vendor.gigaam_timestamps import Word


def words(phrase, step=.7):
    return [Word(w, i * step, (i + 1) * step - .05) for i, w in enumerate(phrase.split())]


def cut(phrase, *, observed=9., safe_end=200000, step=.7, terms=()):
    return SemanticRules(terms).boundary(words(phrase, step), 0, observed=observed, safe_end=safe_end)


@pytest.mark.parametrize("phrase,expected", [
    ("А почему?", 2), ("Что здесь стоит? Правильно. А почему?", 3), ("Почему?", 1),
    ("Итак, это очевидно. Следующий пример.", 3),
    ("Сегодня мы рассмотрим линейные операторы, затем изучим их свойства,", 5),
    ("Сейчас мы хотим сформулировать простое утверждение, потому что оно важно", 6),
    ("Мы уже доказали это утверждение ранее, но теперь посмотрим", 6),
    ("Рассмотрим несколько разных примеров: начнём с первого", 4),
    ("Здесь на доске равенство не, затем ещё один пример", 0),
    ("Речь идёт о том что в, затем про другой вопрос", 0),
    ("Речь идёт о том что потому, что это важно", 0),
    ("Напряжение в этой части цепи составляет 220, вольт", 0),
    ("В этой задаче выражение больше или, равно нулю", 0),
    ("Сейчас мы с вами изучаем линейный, оператор", 0),
    ("Если число положительно, то всё ясно", 0),
    ("Вот наш пример т.е. Иван А. С. Ровно 3.14", 0),
    ("Сначала рассмотрим хорошо известное определение, которое полезно всем", 0),
])
def test_safe_boundary(phrase, expected):
    assert cut(phrase) == expected


def test_glossary_and_safe_end_override_time_pressure():
    phrase = "В этом случае введём полезное понятие особая, точка"
    assert cut(phrase, observed=12.) == 0  # Not yet five seconds to the comma.
    assert cut(phrase, observed=12., step=.9) == 7
    assert cut(phrase, observed=12., step=.9, terms=["особая точка"]) == 0
    assert cut("Что здесь стоит? Правильно.", safe_end=16000) == 0
    assert cut("Вот мы с вами доказали этот результат, но теперь", observed=4.7) == 0
    assert cut("Вот мы с вами доказали этот результат, но теперь", observed=5.1) == 7


@pytest.mark.parametrize("phrase", [
    "Считаем количество всех имеющихся ионов водорода, исследуемого химического соединения",
    "Его добавили в список всемирного наследия, находящегося под угрозой",
    "Сегодня мы обсудим позы йоги, дыхательные упражнения, мантры и визуализации",
    "При этом каждому вектору соответствует буква H, выбранная заранее",
    "Основная тема этого очень длинного доклада, стала темой дискуссии",
    "Этот важный результат, полученный в прошлой лекции, является следствием теоремы",
])
def test_avoid_orphaned_modifiers_and_short_list_items(phrase):
    assert cut(phrase, observed=10., step=.95) == 0


def test_transition_after_list_is_still_safe():
    assert cut("Сегодня мы обсудим позы йоги, дыхательные упражнения, затем перейдём к практике", step=.9) == 7


def test_long_conditional_keeps_both_connectors_and_short_pair_stays_whole():
    speech = "Если на этом интервале функция действительно непрерывна и положительна, то она ограничена"
    assert not cut(speech, step=.35)
    assert cut(speech, step=.6) == 9
    assert not cut(speech.partition(" то ")[0] + " то", step=.6)


@pytest.mark.parametrize("then", ["то", "тогда"])
def test_slow_premise_requires_a_real_consequence(then):
    premise = "Если сервер перестал принимать новые запросы,"
    text = f"{premise} {then} клиент ждёт"
    assert cut(text, step=.9) == 6
    assert cut(text, step=.45) == 0
    assert cut(f"{premise} {then}", step=.9) == 0
    assert cut(f"{premise} {then} как", step=.9) == 0
    assert cut(f"{premise} то есть ошибка", step=.9) == 0


def test_unpunctuated_reformulation_waits_for_the_whole_marker_and_explanation():
    intro = "Здесь мы задаём время ожидания ответа"
    assert cut(intro + " то есть", observed=6.) == 0
    explanation = intro + " то есть таймаут"
    assert cut(explanation, observed=6.) == 6
    assert cut(explanation, observed=4.5) == 0
    assert cut(explanation, observed=6., safe_end=16000) == 0
    assert cut(explanation, observed=6., terms=("ответа то есть",)) == 0


def test_published_subject_can_release_a_complete_clause_before_the_next_packet():
    intro = "Сначала мы обработали все входящие запросы,"
    assert cut(intro + " мы получили", observed=4.6, step=.6) == 6
    assert cut(intro + " мы", observed=4.6, step=.6) == 0
    assert cut(intro + " мы не", observed=4.6, step=.6) == 0
    assert cut(intro + " мы получили", observed=4.6, step=.45) == 0
    assert cut(intro + " которые поступили", observed=4.6, step=.6) == 0


@pytest.mark.parametrize("tail", [
    "то есть теперь", "другими словами нам", "и проверим ответ", "и мы видим",
    "давайте проверим", "кстати здесь", "то есть", "так что",
])
def test_early_restart_requires_the_new_phrase_to_stay_on_the_right(tail):
    intro = "Сейчас мы уже получили результат,"
    speech = words(intro + " " + tail, step=.52)
    rules = SemanticRules()
    assert rules.boundary(speech, 0., observed=4.4, safe_end=64000) == 5
    assert not rules.boundary(speech, 0., observed=4.4, safe_end=32000)
    assert not rules.boundary(speech, 0., observed=4.4, safe_end=64000, continued_condition=True)


@pytest.mark.parametrize("phrase", [
    "Сейчас мы с вами получим результат, и",
    "Сейчас мы с вами получим результат, то",
    "Сейчас мы с вами получим результат, так как",
    "В этой главе рассматриваются датчик и канал передачи",
    "В этой главе рассматриваются датчик, и канал передачи",
    "В этом опыте сравним скорость, а также напряжение",
    "Преподаватель подробно объяснил студентам, что происходит",
    "Сегодня предоставляется скидка только тем, кто пришел",
    "Он просит проверить еще раз объем, не массу",
    "Здесь по теореме эта функция не определена, и проверим значение",
    "Здесь в таблице указано не менее, и проверим ответ",
    "Если на этом участке возникают ошибки, и мы видим",
    "Сначала рассмотрим новое определение, которое помогает нам",
    "Сейчас мы изучаем новый алгоритм, построенный на графе",
    "В этой главе это свойство сети, именно сети передачи данных",
    "Первый из следующих элементов системы, вот этот датчик",
])
def test_unfinished_groups_still_block_early_restart(phrase):
    assert not cut(phrase, step=.43, observed=4.4)


@pytest.mark.parametrize("observed", [4.6, 5.5, 8.1, 12.])
@pytest.mark.parametrize("left,right", [
    ("Мы видим не новую формулу,", "а иной способ"),
    ("Хотя сервер уже принял сообщение,", "следует проверить журнал"),
    ("Так же как вода передаёт тепло,", "так и воздух"),
    ("Прибор измеряет не только скорость,", "но и время"),
    ("Ученик прочитал, что новый двигатель", "работает тише"),
    ("Мы изучаем закон, который знает студент", "и применяет инженер"),
])
def test_additional_breaks_keep_paired_clauses_and_embedded_subjects_together(left, right, observed):
    speech = words(left + " " + right, .55)
    boundary = len(left.split())
    cut = SemanticRules().boundary(speech, 0., safe_end=80000, observed=observed,
                                   pauses=[speech[boundary - 1].end])
    assert cut != boundary


def test_pause_needs_a_restart_not_just_a_verb_or_an_object():
    rules = SemanticRules()
    intro = "Теперь мы уже получили результат"
    speech = words(intro + " и мы видим", step=.5)
    evidence = dict(observed=4.2, safe_end=64000)
    assert not rules.boundary(speech, 0., **evidence)
    pause = (speech[4].end,)
    assert rules.boundary(speech, 0., pauses=pause, **evidence) == 5
    assert not rules.boundary(words("Сначала преподаватель очень долго объяснял решение задачи", .5),
                              0., pauses=pause, **evidence)
    custom = SemanticRules(["результат и мы"])
    assert not custom.boundary(speech, 0., pauses=pause, **evidence)


def test_a_relative_may_narrow_the_antecedent_even_with_a_verb_and_a_pause():
    intro = "Мы уже получили ответ,"
    rules = SemanticRules()
    speech = words(intro + " который пришел", .75)
    clock = dict(observed=5.4, safe_end=64000)
    assert not rules.boundary(speech, 0., **clock)
    assert rules.choose(speech, 0., pauses=[speech[3].end], **clock) == (0, False)
    full = words(intro + " который отправил сервер", .75)
    assert rules.choose(full, 0., **clock) == (0, False)
    assert not rules.boundary(full, 0., safe_end=44000, observed=5.4)
    assert not rules.boundary(full, 0., safe_end=64000, observed=4.9)


@pytest.mark.parametrize("intro,tail", [
    ("Система блокирует доступ пользователям,", "которые нарушили правила"),
    ("Алгоритм возвращает номер страницы,", "которую нужно прочитать первой"),
    ("Клиент отправляет сообщения на узлы,", "которые отвечают быстрее остальных"),
    ("Выбираем только те узлы,", "которым переданы новые данные"),
    ("Новые сообщения записываются в очередь,", "когда клиент не отвечает"),
    ("Программа создаёт дополнительную копию,", "если хватает места"),
    ("Эта программа выполняется так быстро,", "будто данные уже загружены"),
    ("В распределённой системе эти данные", "нужно передавать по сети"),
    ("Число строк в этой таблице", "мы обозначим буквой N"),
    ("Первая библиотека работает на сервере", "и мы не меняем её код"),
    ("Программа завершила обработку запроса", "и передаёт результат клиенту"),
])
def test_pause_must_not_release_a_partial_claim_as_new_words_arrive(intro, tail):
    rule = SemanticRules()
    left = words(intro, 3.6 / len(intro.split()))
    right = [Word(w.text, w.start + 4., w.end + 4.) for w in words(tail, .35)]
    for n in range(1, len(right) + 1):
        count, _ = rule.choose([*left, *right[:n]], 0., observed=right[n-1].end + .2,
                               safe_end=round(left[-1].end * 16000), pauses=[left[-1].end])
        assert count != len(left)


def test_unpunctuated_coordination_waits_for_the_second_predicate():
    rule = SemanticRules()
    left = words("Теперь мы уже получили результат", .6)
    right = [Word("и", 3.4, 3.6), Word("мы", 3.6, 3.9), Word("проверим", 3.9, 4.2)]
    opts = dict(safe_end=48000, observed=4.5)
    assert rule.choose([*left, *right[:2]], 0., **opts) == (0, False)
    assert rule.choose([*left, *right], 0., **opts) == (5, True)


@pytest.mark.parametrize("mark", [":", ";"])
def test_independent_condition_after_a_completed_introduction(mark):
    rule = SemanticRules()
    intro = words("Рассмотрим возможную ошибку в следующем примере" + mark, .9)
    right = [Word("если", 5.5, 5.9), Word("узел", 6., 6.4)]
    options = dict(observed=6.5, safe_end=round(intro[-1].end * 16000))
    assert rule.choose([*intro, *right], 0., **options) == (len(intro), False)
    assert not rule.boundary([*intro, *right], 0., observed=6.5, safe_end=options["safe_end"] - 1)
    assert rule.with_lookahead(intro, right[0], 0., **options, pauses=(), minimum=0.) == (len(intro), False)


def test_confirmed_condition_after_comma_still_qualifies_the_claim():
    rule = SemanticRules()
    intro = words("Сервер принимает запросы от всех клиентов,", .9)
    right = [Word("если", 5.5, 5.9), Word("разрешён", 6., 6.4)]
    options = dict(observed=6.5, safe_end=round(intro[-1].end * 16000))
    assert not rule.boundary([*intro, *right], 0., **options)
    assert not rule.with_lookahead(intro, right[0], 0., **options, pauses=(), minimum=0.)


@pytest.mark.parametrize("amount,unit", [("3", "бита"), ("1,5", "метра"), ("2", "сигмы")])
def test_repeated_quantity_retains_its_defining_clause_even_on_short_packets(amount, unit):
    rule = SemanticRules()
    left = words(f"Полученная разность оказалась равной {amount} {unit},", .85)
    right = [Word(w.text, w.start + 5.4, w.end + 5.4) for w in words(f"а {amount} {unit} это предел.", .4)]
    for i, token in enumerate(right):
        assert not rule.boundary([*left, *right[:i+1]], 0., observed=token.end+.2,
                                 safe_end=round(left[-1].end * 16000))


def test_distinct_quantities_can_introduce_a_new_clause():
    assert cut("Мы получили первые 3 пакета, а 4 пакета ещё ожидаем", step=1.) == 5
    assert cut("Мы получили первые 3 пакета, а теперь начинаем проверку", step=1.) == 5


@pytest.mark.parametrize("intro,tail", [
    ("Мы обработали только запросы,", "которые отправил клиент"),
    ("Мы обработали все запросы,", "которые отправил клиент"),
    ("Мы не удаляли файлы,", "которые остались после"),
    ("Мы уже получили ответ,", "который не содержит"),
    ("Мы уже получили ответ,", "который выше нормы"),
    ("Мы уже получили ответ,", "который 5 минут"),
    ("Длинный запрос нового клиента,", "который прислал данные"),
])
def test_keep_the_restriction_with_the_antecedent_even_at_a_pause(intro, tail):
    speech = words(intro + " " + tail, .75)
    assert not SemanticRules().boundary(speech, 0., safe_end=64000, observed=6., pauses=[speech[3].end])


@pytest.mark.parametrize("marker,linked", [("затем", False), ("допустим", True)])
def test_pending_transition_preserves_the_confirmed_boundary_kind(marker, linked):
    text = "Сначала мы выполнили все необходимые действия,"
    hint = Word(marker, 3.7, 4.)
    model = NativeSegmenter(SimpleNamespace(next_word_hint=lambda: hint), smart_segments=True)
    model.start = model.cue_start = 0
    model.endpoint.origin = 100.
    model.endpoint.endpoint.current_sample = 70000
    model.words = words(text, step=.6)
    assert model.rules.choose([*model.words, hint], 0., observed=4.375, safe_end=69984) == (6, linked)
    cue, = model._sentence()
    assert cue.russian_text == text
    assert cue.joins_next is linked and not cue.next_preview and not model.words
    assert cue.end_sample == round(3.55 * 16000)


@pytest.mark.parametrize("lead", [
    "Как только все процессы завершили работу,",
    "По мере того как увеличивается число потоков,",
    "В то время как первая программа ожидает ответа,",
])
def test_temporal_opener_does_not_abandon_the_main_clause(lead):
    assert not cut(lead + " мы записываем результаты", step=.85)
    assert cut(lead + " мы записываем результаты, затем проверяем") == len(lead.split()) + 3


def test_hesitation_before_a_shared_copula_keeps_the_definition_together():
    stem = "Новая программа обрабатывает наши данные"
    rules = SemanticRules()
    opts = dict(observed=5.5, safe_end=68000, pauses=(3.45,))
    assert not rules.boundary(words(stem + " и является частью проекта"), 0., **opts)
    assert rules.choose(words(stem + " и мы проверим результат"), 0., **opts) == (5, True)


def test_hint_never_breaks_a_protected_tail_or_an_acoustic_limit():
    text = "Сначала мы выполнили все необходимые действия,"
    hint = Word("затем", 3.7, 4.)
    options = dict(observed=4.4, safe_end=64000, pauses=(), minimum=.3)
    rules = SemanticRules()
    published = words(text, step=.6)
    assert not rules.with_lookahead(published, Word("з", 3.7, 4.), 0., **options)
    assert not rules.with_lookahead(published, Word("затем", 5., 5.3), 0., **options)
    assert not rules.with_lookahead(published, hint, 0., **(options | {"safe_end": 32000}))
    assert not rules.with_lookahead(words(text[:-1], .6), hint, 0., **options)
    assert not rules.with_lookahead(words("Если мы выполнили все необходимые действия,", .6),
                                    hint, 0., **options)
    protected = SemanticRules(["действия программы"])
    assert not protected.with_lookahead(published, hint, 0., **options)


def test_new_clause_boundary_identifies_a_link_without_changing_the_forecast():
    rules = SemanticRules()
    opts = dict(observed=4.4, safe_end=64000)
    intro = "Сейчас мы уже получили результат"
    speech = words(intro + ", и проверим ответ", step=.52)
    assert rules.choose(speech, 0., **opts) == (5, True)
    assert rules.boundary(speech, 0., **opts) == 5
    assert rules.choose(words(intro + ". Следующее задание", step=.52), 0., **opts) == (5, False)


@pytest.mark.parametrize("phrase,tail", [
    ("В этом случае решения не", "не"),
    ("Мы видим это потому что", "потому что"),
    ("Рассмотрим этот случай, если там", "если там"),
    ("В этой задаче число больше или", "больше или"),
    ("В системе напряжение 220", "220"),
    ("Теперь мы рассмотрим линейный", "линейный"),
    ("Мы уже доказали вывод.", ""),
])
def test_unfinished_forced_tail(phrase, tail):
    count = SemanticRules().carry_count(words(phrase))
    assert (" ".join(phrase.split()[-count:]) if count else "") == tail


@pytest.mark.parametrize("finish_early", [False, True])
def test_forced_acoustic_split_carries_text_once_and_flushes_on_stop(finish_early):
    class Recognizer:
        resets = 0

        def reset(self):
            self.resets += 1

        def accept(self, _):
            return SimpleNamespace(words=[])

        def finish(self):
            text = "В этом случае решения не" if self.resets == 1 else "существует."
            return SimpleNamespace(words=words(text, .2))

    recognizer = Recognizer()
    splitter = NativeSegmenter(recognizer, smart_segments=True, max_segment_seconds=1.28,
                               pre_roll_ms=0, min_segment_ms=32)
    block = np.zeros(512, np.float32)
    events = []
    for i in range(40 if finish_early else 60):
        events.extend(splitter.process(block, .875, 100 + .032*i))
    assert [event.russian_text for event in events] == ["В этом случае решения"]
    assert events[0].next_preview == "не"
    events.extend(splitter.flush())
    assert not splitter.flush()
    head, tail = events
    assert head.end_sample == tail.start_sample
    assert head.ended_at == tail.started_at
    assert tail.russian_text == ("не" if finish_early else "не существует.")
    assert tail.end_sample == (40 if finish_early else 60) * 512
    assert recognizer.resets == (1 if finish_early else 2)


def test_semantic_cuts_do_not_reset_recognizer_or_emit_a_prediction_as_final():
    resets, pending, previews = [], [], []
    packets = iter([[], [], words("Что здесь стоит?", .45), [Word("Правильно.", 1.5, 2.)], []])
    recognizer = SimpleNamespace(reset=lambda: resets.append(True),
                                 accept=lambda _: SimpleNamespace(words=next(packets)),
                                 preview_end=lambda _: SimpleNamespace(words=words("Это черновик.")),
                                 finish=lambda: SimpleNamespace(words=[]))
    model = NativeSegmenter(recognizer, smart_segments=True, on_pause=pending.append,
                            on_preview=previews.append)
    cues = []
    audio = np.zeros(512, np.float32)
    for i, p in enumerate([.9]*50 + [0.]*4 + [.9]*28):
        cues.extend(model.process(audio, p, i*.032))
    cues.extend(model.flush())
    assert pending[0] == "Это черновик."
    assert [cue.russian_text for cue in cues] == ["Что здесь стоит?", "Правильно."]
    assert len(resets) == 1


def test_priority_slot_rejects_weaker_guesses_and_gives_way_to_confirmed_work():
    busy, resume, second = threading.Event(), threading.Event(), threading.Event()
    calls = []

    class Pipeline:
        translator = SimpleNamespace(actual_device="Vulkan0")

        def translate_text(self, source, *, speculative=False):
            calls.append((source, speculative))
            if len(calls) == 1:
                busy.set()
                assert resume.wait(3)
            else:
                second.set()
            return "完成", SimpleNamespace(translation_seconds=.02)

    worker = SegmentProcessor(Pipeline())
    worker.start()
    try:
        worker.pretranslate("один", priority=3)
        assert busy.wait(3)
        worker.pretranslate("два", priority=2)
        worker.pretranslate("три", priority=1)
        worker.pretranslate("четыре", priority=3)
        resume.set()
        assert second.wait(3)
        worker.enqueue(1, ConfirmedSpeech(0, 16000, 0., 1., False, "три", .1))
        with pytest.raises(ValueError):
            worker.pretranslate("пять", priority=0)
    finally:
        resume.set()
        worker.finish()
    assert calls == [("один", True), ("три", True)]
    assert worker.metrics().pretranslation_hits == 1


def test_prediction_tiers_require_safe_endings():
    rules = SemanticRules()
    assert rules.prediction(words("А почему?"), paused=False) == 1
    assert rules.prediction(words("Мы видим вот это число,"), paused=False) == 2
    assert rules.prediction(words("Мы видим вот это число"), paused=True) == 3
    assert rules.prediction(words("Мы видим вот это число"), paused=False) is None
    assert rules.prediction(words("Мы видим что здесь не"), paused=True) is None


def test_replies_questions_and_incomplete_predicates_are_not_split_the_same_way():
    rules = SemanticRules()
    reply = "Отлично, совершенно верно. Ответ равен двум."
    utterance = words("Это так. " + reply)
    assert rules.boundary(utterance[2:], 1.4, observed=6., safe_end=160000) == 6
    assert cut("Мы знаем что решения не. Существует одно исключение", step=.8) == 0
    assert cut("В этом выражении оператор больше или. Равно нулю", step=.8) == 0
    short = words("Да. Почему так?", step=.25)
    assert rules.boundary(short, 0., observed=2., safe_end=160000, minimum=.3) == 3


@pytest.mark.parametrize("smart", [True, False])
def test_translation_context_only_uses_the_last_confirmed_neighbor_even_on_cache_hits(smart):
    calls = []
    finished = threading.Event()

    class Pipeline:
        translator = SimpleNamespace(actual_device="Vulkan0")

        def translate_text(self, source, *, speculative=False, previous=""):
            calls.append((source, speculative, previous))
            if speculative:
                finished.set()
            return "已翻译", SimpleNamespace(translation_seconds=.01)

    ready = threading.Event()
    worker = SegmentProcessor(Pipeline(), smart_segments=smart, clock=lambda: 3.,
                              on_result=lambda _: ready.set())
    worker.start()
    try:
        worker.enqueue(1, ConfirmedSpeech(0, 16000, 0., 1., False, "Пример.", .1))
        assert ready.wait(3)
        worker.pretranslate("Что здесь стоит?")
        assert finished.wait(3)
        worker.enqueue(2, ConfirmedSpeech(16000, 32000, 1., 2., False, "Что здесь стоит?", .1))
        worker.enqueue(3, ConfirmedSpeech(32000, 48000, 2., 3., False, "А почему?", .1))
        worker.enqueue(4, ConfirmedSpeech(48000, 64000, 3., 4., False, "Следующая фраза.", .1))
        worker.enqueue(5, ConfirmedSpeech(480000, 496000, 30., 31., False, "А теперь?", .1))
    finally:
        worker.finish()
    assert not worker.fatal_error and worker.metrics().pretranslation_hits == 1
    assert calls == [
        ("Пример.", False, ""), ("Что здесь стоит?", True, "Пример." if smart else ""),
        ("А почему?", False, "Что здесь стоит?" if smart else ""),
        ("Следующая фраза.", False, ""), ("А теперь?", False, "")]
    assert worker._previous is None and worker._cached is None


@pytest.mark.parametrize("phrase,expected", [
    ("По нашей договорённости это так, а у коллег иначе", 5),
    ("В действительности это не так, а совсем иначе", 0),
    ("Пояснение ещё не окончено так, как нам хотелось", 0),
    ("График функции имеет два разрыва, поскольку в этих точках", 5),
    ("Мы получим здесь другой результат, то есть начнём сначала", 5),
    ("Мы нашли очень похожее решение в данном случае мы получаем", 0),
    ("Мы уже получили очень похожее решение в данном случае мы получаем", 6),
    ("В этом письме автор написал «Попробуем решить задачу»", 5),
    ("В этом письме автор написал Ивану Петровичу, Иван Петрович ответил", 7),
    ("Здесь можно выбрать только один случай, чтобы избежать повтора", 6),
    ("Здесь приведён ещё один пример для того, чтобы пояснить", 0),
    ("Можно или взять первый из этих векторов, или рассмотреть другой", 7),
    ("Пусть это число меньше или равно нулю", 0),
])
def test_linguistic_transitions_keep_contrast_causal_and_purpose_groups(phrase, expected):
    assert cut(phrase) == expected


def test_after_a_long_pause_keep_the_preposition_with_its_object():
    phrase = "Мы уже всё это обсуждали на прошлой лекции"
    speech = words(phrase, .8)
    rules = SemanticRules()
    assert not rules.boundary(speech, 0., observed=9., safe_end=160000)
    for w in speech[5:]:
        w.start += 1.4
        w.end += 1.4
    assert rules.boundary(speech, 0., observed=9., safe_end=160000) == 5
    assert not rules.boundary(speech, 0., observed=4.5, safe_end=160000)
    custom = SemanticRules(["обсуждали на прошлой лекции"])
    assert not custom.boundary(speech, 0., observed=9., safe_end=160000)


def test_glossary_prefix_survives_a_forced_acoustic_boundary():
    rest = words("русской литературы XX века. Учебное пособие")
    title = "История русской литературы XX века. Учебное пособие"
    rules = SemanticRules([title])
    assert rules.boundary(rest, 0., observed=6., safe_end=160000) == 4
    assert not rules.boundary(rest, 0., observed=6., safe_end=160000, prefix="История")


@pytest.mark.parametrize("intro,continuation", [
    ("Это одно из имён того типа,", "как Первый или Второй"),
    ("В старину детей часто называли", "по порядку рождения"),
    ("В данном случае сумма оказалась в полном соответствии", "с нашим расчётом"),
])
def test_long_hesitation_does_not_separate_examples_or_complements(intro, continuation):
    speech = words(intro + " " + continuation, .8)
    for w in speech[len(intro.split()):]:
        w.start += 1.4
        w.end += 1.4
    assert not SemanticRules().boundary(speech, 0., observed=10., safe_end=200000)


def test_short_question_with_its_own_lead_in_does_not_repeat_the_previous_clause():
    worker = SegmentProcessor(SimpleNamespace(), smart_segments=True, clock=lambda: 3.)
    worker._previous = (1, 2., "предыдущая часть")
    assert worker._context(2, "Что это?") == "предыдущая часть"
    assert not worker._context(2, "за то, Ты решишь дело?")
    assert not worker._context(2, "Правильно. А почему?")


def test_published_quotation_can_release_the_introduction_before_the_next_packet():
    quote = 'Здесь автор прямо сказал: «Сначала решите задачу»'
    assert cut(quote, step=.7, observed=3.9) == 4
    assert cut(quote, step=.7, observed=3.9, safe_end=32000) == 0
    assert cut("Здесь автор прямо сказал, что задача решена", step=.7, observed=3.9) == 0


@pytest.mark.parametrize("category", ["того типа", "такого вида", "подобного рода"])
def test_long_example_list_keeps_its_confirmed_category_as_context(category):
    intro = f"Здесь собраны все наиболее известные нам примеры {category},"
    examples = "как Первый, Второй и Третий"
    assert cut(intro + " " + examples, step=.45) == len(intro.split())
    worker = SegmentProcessor(SimpleNamespace(), smart_segments=True, clock=lambda: 4.)
    worker._previous = (5, 3., intro)
    assert worker._context(6, examples) == intro
    assert not worker._context(6, "Новый раздел")
    assert not worker._context(6, examples, at=16.)
    assert not worker._context(7, examples)
    worker._previous = (5, 3., "Неизвестно,")
    assert not worker._context(6, examples)


@pytest.mark.parametrize("intro,has_premise", [
    ("Если учесть первые три примера, кроме того, что", True),
    ("Мы учли первые три примера, кроме того, что", False),
    ("Если сравнить, то всё понятно. Кроме того, что", False),
])
def test_conditional_continuation_lasts_only_across_the_actual_acoustic_cut(intro, has_premise):
    # Publish the end of the clause, but leave the final period for flush.
    # Otherwise ordinary sentence completion can also produce a second cue.
    remainder = "нам сейчас показали ещё один очень интересный вариант, то ответ будет простым."

    class Recognizer:
        resets = packets = 0

        def reset(self):
            self.resets += 1
            self.packets = 0

        def accept(self, _):
            self.packets += 1
            emit = self.resets == 2 and self.packets == 8
            return SimpleNamespace(words=words(remainder, .42)[:-1] if emit else [])

        def finish(self):
            return SimpleNamespace(words=words(intro, .48) if self.resets == 1 else words(remainder, .42)[-1:])

    recognizer = Recognizer()
    splitter = NativeSegmenter(recognizer, smart_segments=True, max_segment_seconds=7.68,
                               pre_roll_ms=0, min_segment_ms=32)
    block = np.zeros(512, np.float32)
    cues = []
    for i in range(407):
        cues.extend(splitter.process(block, .875, .032*i))
    assert cues[0].forced_split
    assert len(cues) == 1 + int(has_premise)
    if has_premise:
        assert cues[1].russian_text.startswith("что нам")
        assert cues[1].russian_text.endswith("вариант,")
    cues.extend(splitter.flush())
    assert " ".join(c.russian_text for c in cues) == intro + " " + remainder
    assert all(a.end_sample == b.start_sample for a, b in zip(cues, cues[1:]))
    assert recognizer.resets == 2


@pytest.mark.parametrize("intro,continuation", [
    ("Главное в этом рассуждении остаётся прежним:", "что решение есть"),
    ("Здесь начинается вторая часть нашего доказательства,", "как обычно, с предположения"),
    ("По условию получено ровно одно решение,", "и, соответственно, один ответ"),
])
def test_context_accompanies_explicit_explanations(intro, continuation):
    assert cut(intro + " " + continuation, step=.8) == len(intro.split())
    worker = SegmentProcessor(SimpleNamespace(), smart_segments=True, clock=lambda: 3.)
    worker._previous = 1, 2., intro
    assert worker._context(2, continuation) == intro
    assert not worker._context(2, "Независимая фраза.")
    assert not worker._context(2, continuation, at=12.)


@pytest.mark.parametrize("phrase,expected", [
    ("если завтра то потом если дождь", 2),
    ("если завтра будет холодно если дождь", 2),
    ("если он потому что", 4),
    ("если, он, не", 3),
    ("если завтра, ни", 3),
    ("если завтра то всё хорошо", 0),
])
def test_forced_cut_keeps_latest_unfinished_premise_and_longest_tail(phrase, expected):
    assert SemanticRules().carry_count(words(phrase)) == expected


def test_silence_drain_allows_same_preview_again():
    seen = []
    segmenter = NativeSegmenter(None, on_preview=seen.append, smart_segments=True)
    segmenter._carry = ConfirmedSpeech(0, 16000, 0., 1., True, "не", .1)
    segmenter._preview()
    assert len(segmenter._drain_carry()) == 1
    segmenter.words = words("не")
    segmenter._preview()
    assert seen == ["не", "не"]


@pytest.mark.parametrize("gap", [4., 8., 8.01])
@pytest.mark.parametrize("carry", [True, False])
def test_prediction_uses_same_speech_start_as_confirmation(gap, carry):
    calls = []
    done = threading.Event()

    class Pipeline:
        translator = SimpleNamespace(actual_device="Vulkan0")

        def translate_text(self, source, *, speculative=False, previous=""):
            calls.append((source, previous))
            done.set()
            return "答案", SimpleNamespace(translation_seconds=.01)

    start = 101. + gap
    worker = SegmentProcessor(Pipeline(), smart_segments=True, clock=lambda: start + 5.)
    model = NativeSegmenter(None, smart_segments=True, on_prediction=worker.pretranslate)
    model.endpoint.origin = 100.
    model.cue_start = round((start - 100. + (1. if carry else 0.))*16000)
    if carry:
        model._carry = ConfirmedSpeech(0, 16000, start, start+1., True, "А", .01)
    worker.start()
    try:
        worker.enqueue(1, ConfirmedSpeech(0, 16000, 100., 101., False, "Пример.", .01))
        assert done.wait(2.)
        done.clear()
        model._predict(words("почему?" if carry else "А почему?"), paused=False)
        assert done.wait(2.)
        worker.enqueue(2, ConfirmedSpeech(0, 80000, start, start+5., False, "А почему?", .01))
    finally:
        worker.finish()
    assert calls == [("Пример.", ""), ("А почему?", "Пример." if gap <= 8 else "")]
    assert worker.metrics().pretranslation_hits == 1


def test_late_punctuation_does_not_trigger_another_early_translation():
    assert cut("! Следующее слово") == 0
    assert cut("! А потом?") == 3
    assert SemanticRules().prediction(words("!»"), paused=True) is None


@pytest.mark.parametrize("fragment", [
    "не менее", "не более", "не должно превышать", "за исключением",
    "если и только если", "LEFT OUTER JOIN", "GROUP BY", "ORDER BY",
    "INSERT INTO", "DELETE FROM", "WHERE", ">=",
])
def test_a_required_operand_follows_the_acoustic_cut_once(fragment):
    phrase = "Сейчас мы запишем " + fragment
    rules = SemanticRules()
    tail = rules.carry_count(words(phrase))
    assert phrase.split()[-tail:] == fragment.split()
    assert rules.prediction(words(phrase), paused=True) is None


def test_only_a_possible_continuation_protects_an_ambiguous_prefix():
    phrase = "Сейчас мы рассмотрим очень полезную систему, затем обсудим решение"
    terms = ("систему управления базами данных",)
    assert cut(phrase, terms=terms, step=.9) == cut(phrase, step=.9) == 6
    assert cut(phrase.replace("затем", "управления"), terms=terms, step=.9) == 0
    assert SemanticRules(terms).carry_count(words("изучаем систему управления")) == 2
    # Spelling of the published tokens remains unchanged.
    assert cut("Сначала посмотрим на пример удаленного, вызова метода", step=1.1,
               terms=("удалённого вызова метода",)) == 0


def test_forecast_does_not_advance_or_retime_the_confirmed_prefix():
    guesses = []
    model = NativeSegmenter(None, smart_segments=True, on_prediction=lambda s, **kw: guesses.append(s))
    model.start = model.cue_start = 0
    model.endpoint.origin = 100.
    model.endpoint.endpoint.current_sample = 76800
    model.words = words("Мы уже доказали это утверждение ранее, но теперь", step=.58)
    before = model.words.copy()
    assert not model._sentence()
    assert model.cue_start == 0 and model.words == before
    assert guesses == ["Мы уже доказали это утверждение ранее,"]
    model.endpoint.endpoint.current_sample = 86400
    cue, = model._sentence()
    assert cue.russian_text == guesses[0]
    assert cue.end_sample == round(before[5].end * 16000)
    assert [w.text for w in model.words] == ["но", "теперь"]


def test_last_two_exact_candidates_survive_a_punctuation_revision_but_expire_at_commit():
    from live_subtitles.realtime.segment_processor import QueuedSegment

    calls = []

    class Pipeline:
        translator = SimpleNamespace(actual_device="Vulkan0")

        def translate_text(self, source, *, speculative=False):
            calls.append((source, speculative))
            return ("句号" if source.endswith(".") else "问号"), SimpleNamespace(translation_seconds=.01)

    worker = SegmentProcessor(Pipeline(), smart_segments=True)
    for s in ("Пример,", "Пример.", "Пример?", "Пример."):
        worker._pretranslate(1, s)
    assert len(calls) == 3
    assert worker._lookup(worker._prediction_key(1, "Пример,", "")) is None
    speech = ConfirmedSpeech(0, 16000, 1., 2., False, "Пример.", .1)
    result = worker._process(QueuedSegment(1, speech, 2., 2.))
    assert len(calls) == 3 and result.chinese_text == "句号"
    assert worker.metrics().pretranslation_hits == 1
    assert worker._cached is worker._alternate is None
    worker._process(QueuedSegment(2, speech, 3., 3.))
    assert calls[-1] == ("Пример.", False)
