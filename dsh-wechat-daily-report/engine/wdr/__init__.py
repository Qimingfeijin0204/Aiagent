"""WDR — 微信日报机器人（独立程序）.

模块划分（写入范围，供并行开发时避免冲突）:

* ``wdr/models.py``     共享数据模型（Lead 维护，只读契约）
* ``wdr/wechat/``       微信消息源适配器（负责人：wechat-adapter）
* ``wdr/report/``       模板解析 / 汇总 / 渲染（负责人：report-engine）
* ``wdr/config.py``     配置加载与校验（Lead）
* ``wdr/pipeline.py``   采集 → 汇总 → 渲染 流水线（Lead）
* ``wdr/cli.py``        命令行入口（Lead）
* ``wdr/scheduler.py``  定时任务注册（Lead）
"""

__version__ = "0.1.0"
