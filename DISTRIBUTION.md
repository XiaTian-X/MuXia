# 幕夏 MùXià 授权补充与包内路径

2026 年 12 月 13 日，夏 Xià 以个人身份对下表各文件中有权授权的原创部分采用《允夏宽松许可证》（`yunxia-license`），公开署名为夏 Xià。基准版和本次随附版本均为 `2026.12.12`。接收者可对这些内容完整选用基准版或同一协议的任一后续正式版。[许可全文](LICENSE.md) · [项目授权范围与选版声明](PROJECT-RIGHTS.md)

2026 年 12 月 28 日，夏 Xià 确认下表更新的主 Skill 入口与新增的专项核查指引沿用上述署名、基准版和后续版本选择。配套的规夏规范和 Skill 需另行取得，沿用各自许可。

2026 年 12 月 29 日，夏 Xià 确认主 Skill 入口和《创作与交接》中按需查询关联设计的修订沿用上述署名、基准版和后续版本选择。

2026 年 12 月 30 日，夏 Xià 确认《现场剪辑与交付》中新增的离线审阅指引沿用上述署名、基准版和后续版本选择。审阅使用的作品、媒体和第三方字体不在授权范围内。

2027 年 1 月 1 日，夏 Xià 确认《现场剪辑与交付》中新增的资料库指引沿用上述署名、基准版和后续版本选择。作品、媒体、验证数据和第三方内容不在本次授权范围内。

2027 年 1 月 1 日，夏 Xià 确认《创作与交接》中关于设备号变化和关联设计身份核对的修订沿用上述署名、基准版和后续版本选择。本机登记、配置和作品资料不在本次授权范围内。

2027 年 1 月 2 日，夏 Xià 确认《专项核查与恢复》中关于本机位置核验和迁址的修订沿用上述署名、基准版和后续版本选择。作品、授权记录、本机位置凭证和验证数据不在本次授权范围内。

2027 年 1 月 2 日，夏 Xià 确认《专项核查与恢复》中关于旧试排取代和重开的修订沿用上述署名、基准版和后续版本选择。实际作品、核查记录、本人决定和验证资料不在本次授权范围内。

## 主 Skill 与 Git 钩子

| 源码仓库路径 | 内容 SHA-256 |
| --- | --- |
| `.agents/skills/muxia/SKILL.md` | `ce151e7e7a98f873b4d6fdc54ac8cbec1a47f1735665727f280fc36257bde731` |
| `.agents/skills/muxia/agents/openai.yaml` | `5634dc07d182dcd26a53513a34cc3b9a5b3727135ca427f8ef43963b8c2a76f2` |
| `.agents/skills/muxia/references/创作与交接.md` | `03b2828896d9431ba18b69e3dc56d088a6bccaa2b8f94e63668820d8b1d9cb56` |
| `.agents/skills/muxia/references/平台适配.md` | `34d1c6557ef7b66e773b1b349f25bc497c3c1deddc78a305ba093fff55de079d` |
| `.agents/skills/muxia/references/专项核查与恢复.md` | `aeaff0e4b5b4579ad4ad5e65bd93c2cba36c073f3637397eb1ce2f548fa5913b` |
| `.agents/skills/muxia/references/现场剪辑与交付.md` | `af8aa7ee88c443dbb9a9283f2a34b379a6575937137112d4d1755ad0d02d7a78` |
| `.githooks/muxia_secret_checks.py` | `4a9df0c378685d289a07cd93db6241f4fd61cdc1f290b5f1946b1179271d9ba2` |
| `.githooks/pre-commit` | `b610d0ca906b30282143e98e699d3e1d89be5ddf5c7858a825df7801a41210f3` |

## 如何核对发行包

两个 ZIP 的 `RELEASE.json` 列出包内文件与摘要。按下表找到对应的源码路径，即可与项目授权范围和本页的摘要逐项核对。

| 交付形式 | 包内路径与源码路径的对应关系 |
| --- | --- |
| 公开发行包 | 包根 `README.md` 对应 `packaging/README.release.md`。其余随附源码、主 Skill、模板和规则沿用仓库路径。 |
| 独立主 Skill 包 | 包根对应 `.agents/skills/muxia/`。`assets/templates/` 和 `assets/rules/` 分别对应仓库的 `templates/` 和 `rules/`。 |

创作者的作品和私人资料由各自的权利人决定如何使用。标识、规夏规范副本及第三方组件按各自的授权和使用条件处理。
