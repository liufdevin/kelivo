# ComfyUI 配置与运行

需要对话绑定工作区、启用工作区的文件和 `shell` 工具，并在该环境中准备 Python 3.9 或更新版本。脚本只用 Python 标准库。ComfyUI 服务默认是 `http://127.0.0.1:8188`。移动沙箱或其他机器上的服务使用工作区环境变量 `WENAI_COMFY_URL` 指定可访问的 HTTP(S) 地址。若图像与语音分开部署，可额外设置 `WENAI_TTS_COMFY_URL`。按接入地址配置服务，本技能包提供工作流、参考图和运行脚本，ComfyUI 节点及模型由服务端提供。

将当轮提示词和语音台词写到聊天的临时目录，使用 `write_file` 写入 UTF-8，避免把用户文本拼进 Shell 命令。接着用**一次** `shell` 调用运行下列命令。把尖括号中的路径替换为当前工具给出的实际绝对路径。在 Windows PowerShell 用 `python`，在 POSIX 环境用 `python3`。

```text
python3 "<技能目录>/scripts/render.py" --prompt-file "<临时目录>/prompt.txt" --speech-file "<临时目录>/speech.txt" --output-dir "<聊天目录>/outputs"
```

默认写实模式用英文自然语言描述角色外观、姿势、场景、镜头和光线。写实管线默认上传 [原分支角色参考图](../assets/face-real.jpg) 到配置的 ComfyUI 实例。若用户给出虚构成年角色的参考图，传 `--reference "<附件绝对路径>"`。服务地址和附件来源以用户或工作区的配置为准。

显式请求二次元时附加 `--image-mode anime`，提示词采用 Danbooru 逗号标签。请求 GIF 时改用 `--image-mode gif`，可另用 `--motion-file` 提供动作描述。指定 Pony 时用 `--image-mode pony`。图像或语音部分失败之后，可以按用户要求用 `--only image` 或 `--only voice` 补单项。命令超时不代表 ComfyUI 取消任务，先按返回的 `prompt_id` 检查对应实例。

脚本以 JSON 返回分别属于 `image` 和 `voice` 的状态，以及存储在 `--output-dir` 的 `files` 文件名。把已成功保存的图片或 GIF 内联到回复中，例如 `![场景图](kelivo://chat/outputs/<实际文件名>)`，用 `[语音](kelivo://chat/outputs/<实际文件名>)` 附上音频文件。只引用本轮实际存在的产物。两条工作流会同时提交，同一 ComfyUI 实例仍按自己的队列调度生成。

| 模式 | 工作流 API 文件 | 输入 | 产物 | 服务端主要依赖 |
| --- | --- | --- | --- | --- |
| 默认写实 | `nsfw-real-v1.0.json` | 节点 `85.value` 提示词，`76.image` 参考图 | 节点 `77` 的 PNG | MOSS-Image SFT turbo 与 LoRA，Krea2 turbo 与 identity LoRA，对应的 CLIP、VAE 与自定义节点 |
| 二次元静图 | `nsfw-anime-v2.0.json` | `17.string_b` | 节点 `7` 的 PNG | WAI Illustrious SDXL、asanagi LoRA |
| 二次元 GIF | `nsfw-anime-v3.0.json` | `29.value` 静帧，`241.value` 动作 | 节点 `243` 的 GIF | WAI Illustrious、Wan I2V、VHS 以及图中节点 |
| Pony 静图 | `nsfw-anime-v1.0.json` | `74.string_b` | 节点 `15` 的 PNG | Pony V6 XL、对应 LoRA 和 SDXL VAE |
| 默认语音 | `voice-qwen.json` | `2.text` | 节点 `3` 的音频，默认 Opus | Qwen3-TTS CustomVoice、自定义 TTS 与 SaveAudioAdvanced 节点 |

`workflows/` 中带 `-raw.json` 后缀的文件可导入 ComfyUI 界面，其他 JSON 用于 API。模型和插件的准确名称以图内节点为准。使用 GUI 单独试运行时，在节点 `76` 选择上传后的参考图，语音在节点 `1` 调整音色和情绪。

工作流和空白模板来自 WenAI 的 `main`（`7b413b2`）、`real`（`f47194b`）与 `voice`（`5e43eb7`）。
