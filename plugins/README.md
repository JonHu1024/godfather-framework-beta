# Cordis 外部热插拔插件目录

`plugins/` 是专门用来放**你自己的业务扩展脚本**的。不用改 Godfather 主框架代码，往这里放一个 `.py` 文件（或 `<插件名>/plugin.py` 目录），就能在网页 **「设置 → 插件管理」** 点 **「扫描 ./plugins/ 外部插件」** 直接加载生效，改完代码还能在线点 **「热重载」**。

## 快速规则

1. **命名约定**：以下划线 `_` 开头的文件不会被扫描器自动装载（比如同目录下的示例模板 `_example_custom_taskpack.py`）。要试用它，复制成不带下划线的文件名即可，例如 `plugins/demo_echo_taskpack.py`。
2. **插件入口规范**：每个插件需要提供 `PLUGIN_META`（`PluginMeta`）和 `apply(ctx: CordisContext)`。
3. **必须用 `ctx.effect(...)` 包住注册**：无论是注册新任务包（`taskpacks.register(...)`）、后台作业处理器（`queue.register_disposable(...)`）、提供方（`providers.register(...)`），还是挂载事件监听（`ctx.on(...)`），都放进 `ctx.effect(...)`。这样当你停用或热重载插件时，Cordis 会自动按反序把旧回调、旧处理器干净卸载掉，不会留下脏状态。

更完整的内核机制见 [系统架构与安全边界](../docs/01-architecture.md)。
