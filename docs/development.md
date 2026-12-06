# 0.6.0 开发与验证

开发环境使用 Windows x64 和 Python 3.11–3.13。以下命令在已激活的项目虚拟环境里从仓库根目录运行。模型、编译工具和评测数据只用于相应阶段。

```powershell
python -m pip install -e ".[dev,packaging]"
python -m ruff check src tests
python -m mypy
python -m pytest -q --cov --cov-report=term:skip-covered --cov-fail-under=76
```

Ruff 检查所有运行时源码与测试，mypy 对整个应用及无注解函数体执行检查。字幕事件、传输、状态、排队和归档等九个模块还要求所有函数提供参数及返回值类型。pytest 的覆盖率同时统计语句与分支。Windows CI 在三种 Python 版本上执行同样的源码检查。公开课堂回放和模型实测单独运行，使用分发包所需的真实资产。[CI 配置](../.github/workflows/tests.yml)

## 课堂评测

固定录音为 `dangrebenkin/long_audio_youtube_lectures` 的 `a25340ff06f52197571e93bed55435d57f4825ca`，回放前验证整个 parquet 的 SHA-256。数学课为 savvateev，语言学课为 zaliznyak。短句质量评测使用固定版本 FLEURS 的 24 条俄语音频和对齐中文参考。以下示例中的 `$lecture` 指向录音，`$run` 指向新的本地实验目录。回放器以真实时钟替代麦克风输入，保留 GUI、子进程、ONNX、llama.cpp、字幕动画和 SRT。[录音读取与校验](../benchmarks/replay_lecture.py)

```powershell
$assets = "output/unified-assets"
python benchmarks/fetch_fleurs.py "$run/fleurs" --count 24
python benchmarks/evaluate_release.py $assets "$run/fleurs" $lecture "$run/accuracy.json"
python benchmarks/translation_context.py $assets "$run/context.json" --paired
$env:LOCALAPPDATA = Join-Path $run "user"
$env:HF_HUB_OFFLINE = "1"
$env:TRANSFORMERS_OFFLINE = "1"
python benchmarks/replay_gui_incident.py $lecture "$assets/vad/silero_vad.onnx" "$run/soak" --seconds 7200
python benchmarks/check_classroom_release.py "$run/soak" "$run/audit.json"
```

回放进行时，在另一个 PowerShell 窗口运行 `benchmarks/watch_replay_memory.ps1 -LogDirectory "$run/user/ru-zh-live-subtitles/logs" -GuiOutput "$run/soak" -TimeoutMinutes 135`。报告记录各进程私有内存、工作集、累计 CPU、句柄和 GUI 资源。检查器核对完整音频块数和两份 SRT。可传 `--baseline` 加旧版同一起点的双语 SRT，排除短录音结束时强制刷新的最后一段。

同一回放器支持两种可复现故障。分别使用新的输出目录和用户日志目录，运行 `--seconds 55 --stall-after 25` 或 `--seconds 64 --kill-after 1`。前者在保留设备句柄时停止回调，后者关闭本次模型实例的翻译子进程。单元测试还覆盖译文排队、持久化失败、管道半帧和字幕重复生成。

## 本地离线包

按统一模型对应的固定资产清单准备 `output/unified-assets`。用 `python -m PyInstaller --distpath <dist> --workpath <build> packaging/offline.spec` 冻结运行时。向 ISCC 传入 `/DRuntimeDir=<dist>/ru-zh-subtitles`、`/DAssetsDir=<assets>`、`/O<本地输出目录>` 及 `packaging/offline.iss`。独立目录验收可用安装参数 `/VERYSILENT /VALIDATION=1 /NOICONS /NORESTART /DIR=<目录>`。在安装后的程序上运行 `verify-install --audio <PCM16 WAV> --report <新 JSON>`，逐条比较俄文、中文和音频时间戳。[模型与资产来源](unified-release.md) · [打包工程](../packaging/offline.iss)
