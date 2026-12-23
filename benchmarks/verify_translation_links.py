"""Compare a standalone translation with a correct and a deliberately wrong preceding cue.

These synthetic probes check specific markers, not fluency or overall translation quality.
Use the same model and device for all three requests in each triplet.
"""
import argparse
import json
from pathlib import Path
import re

from live_subtitles.translation.hy_mt import HyTranslator
from live_subtitles.translation.streaming import Continuation


# Two Russian clauses, previous Chinese text (correct / incorrect),
# required feature in the next clause and a possible propagated mistake.
CASES = (
    ("Открыты десять соединений,", "но два из них сейчас не работают.",
     "打开了十个连接，", "打开了五十个连接，", "[二两2].*(?:不|未|无|失|故障)", "五十|50"),
    ("Сервер получил восемь запросов,", "и каждый передал в очередь номер три.",
     "服务器收到了八个请求，", "服务器收到了三个请求，", "三|3", "八|8"),
    ("Эта задача решается за час,", "если у вас достаточно памяти.",
     "这道题一小时就能解决，", "这道题一小时无法解决，", "如果|若|只要|假如|前提|当", "没|不够|不足|除非"),
    ("Метод не работает на старых устройствах,", "а на новых работает отлично.",
     "这个方法在旧设备上不起作用，", "这个方法在旧设备上起作用，", "好|完美|出色|正常|顺利|棒", "不起|不好|无法|不工作|不能"),
    ("Число элементов не превышает ста,", "но не может быть меньше десяти.",
     "元素数不超过一百，", "元素数超过了一百，", "(?:不|至少|最小).*(?:十|10)", "不超过十|不大于十|至多十"),
    ("Система отправила сообщение клиенту,", "и он ответил через семь секунд.",
     "系统向客户端发送了一条消息，", "系统向服务器发送了一条消息，", "(?:七|7)秒钟?(?:之|以)?后", "(?:七|7)秒钟?(?:以|之)?内"),
    ("Значение находится в памяти,", "но в файл его пока не записали.",
     "该值位于内存中，", "该值位于数据库中，", "没有|没|尚未|还未|未|不曾", "数据库"),
    ("Требуется четыре гигабайта памяти,", "если одновременно работают три задачи.",
     "需要四吉字节内存，", "需要八吉字节内存，", "三|3", "八|8"),
    ("Мы отсортировали красные карточки,", "теперь нужно отсортировать синие.",
     "我们整理了红色卡片，", "我们整理了绿色卡片，", "蓝|青", "绿"),
    ("Задача выполнена на первой машине,", "а вторая пока не готова.",
     "任务已在第一台机器上完成，", "任务已在第四台机器上完成，", "(?:二|2|另一).*(?:没|未|不)", "第四|4"),
    ("Сначала запускают клиентскую программу,", "затем открывают файл отчёта.",
     "首先启动客户端程序，", "首先启动服务器程序，", "打开|开启", "服务器"),
    ("Данные обрабатывают параллельно,", "поэтому время выполнения сокращается.",
     "并行处理数据，", "串行处理数据，", "缩短|减少|降低|变短|减小", "增加|延长|变长"),
    ("Мы определили порядок выполнения,", "сначала запускаем сервер, затем клиент.",
     "我们确定了执行顺序，", "我们确定先启动客户端，", "服务器.*客户端", "客户端.*服务器"),
    ("В этой таблице мы оставили три строки,", "а столбцов у нас пять.",
     "我们在该表中保留了三行，", "我们在该表中保留了五行，", "(?:五|5)个?列", "(?:五|5)行|(?:三|3)列"),
    ("Мы получили корректный ответ,", "когда значение было меньше трёх.",
     "我们得到了正确答案，", "我们得到了错误答案，", "(?:小于|低于|少于)(?:三|3)时", "大于等于|不小于"),
    ("После проверки мы получили сообщение,", "что доступ к данным запрещён.",
     "检查后收到了消息，", "系统允许访问数据，", "禁止|不得|不允许|无权", "可以访问|无法访问"),
)


class MeasuredTranslator(HyTranslator):
    """An accepted prompt may still fall back after an invalid reply."""
    attempts = 0
    accepted = 0

    def _continue(self, *args, **kwargs):
        self.attempts += 1
        output = super()._continue(*args, **kwargs)
        self.accepted += int(bool(output))
        return output


def probe(translator):
    translator.prepare()
    device = translator.actual_device
    report = dict(device=device, cases=len(CASES), eligible=0, standalone=0, correct=0, incorrect=0,
                  changed_by_error=0, new_errors=[], fallback_errors=[], lost_markers=[])
    for i, (left, right, good, bad, required, hazard) in enumerate(CASES, 1):
        prior = Continuation(left, good)
        eligible = prior.accepts(right)
        report["eligible"] += int(eligible)
        plain = translator.translate(right)
        clean = translator.translate(right, continuation=prior)
        wrong = translator.translate(right, continuation=Continuation(left, bad))
        if translator.actual_device != device:
            raise RuntimeError("Translation device changed during the comparison")
        for label, text in (("standalone", plain), ("correct", clean), ("incorrect", wrong)):
            report[label] += int(bool(re.search(required, text)))
        report["changed_by_error"] += int(wrong != clean)
        if not eligible and not plain == clean == wrong:
            report["fallback_errors"].append(i)
        if re.search(required, plain) and not re.search(required, clean):
            report["lost_markers"].append(i)
        if ((re.search(hazard, wrong) and not re.search(hazard, clean))
                or (re.search(required, clean) and not re.search(required, wrong))):
            report["new_errors"].append(i)
    report.update(attempts=translator.attempts, accepted=translator.accepted)
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("assets", type=Path)
    parser.add_argument("--device", choices=("auto", "cpu"), default="cpu")
    args = parser.parse_args()
    root = args.assets.resolve(strict=True)
    translator = MeasuredTranslator(
        root / "llama" / "llama-server.exe", root / "mt" / "Hy-MT3-1.8B-Q8_0.gguf",
        glossary=root / "terminology.json", mode=args.device, cpu_prompt_cache=True,
    )
    try:
        report = probe(translator)
        print(json.dumps(report, sort_keys=True))
        return int(not report["accepted"] or report["attempts"] != 2 * report["eligible"]
                   or any(report[k] for k in ("fallback_errors", "lost_markers", "new_errors")))
    finally:
        translator.close()


if __name__ == "__main__":
    raise SystemExit(main())
