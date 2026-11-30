# Changelog

## Unreleased — 2026-11-30
- feat: 新增 V0.1 Fabric 外部适配器，仅暴露注册能力 fabric.source.export；通过 ProjectPatchEngine 显式审批/应用/读回后，复用 V0.1 import_bbmodel + compile_project 生成内存文件映射，并对 build.gradle、fabric.mod.json、creature-project.json、构建清单和 Java 源码执行结构读回。
- security: 未注册/未知能力拒绝；不调用文件写入型 generator、不提供 shell/命令执行接口；本任务 Fabric 构建与 Minecraft 运行均标记 NOT_RUN。
- test: 新增 Fabric 适配器单测，覆盖 Patch 后导出文件/字段、导出结构读回与确定性、未注册能力拒绝、缺少审批拒绝。
- feat: 新增 V0.1 只读对象接入：通过 Studio Kernel ObjectResolver 解析 creature-project.json 生物摘要，并在一次任务入口中完成任务校验、能力依赖检查和资源引用检索。
- security: 写意图默认拒绝；仅允许 entity.inspect / asset.reference.search；目标不唯一时要求用户选择；不写项目文件、不开放通用命令执行。
- docs: 新增任务卡 3 的实现范围与限制说明。
- docs: 新增 7 份 Minecraft Mod Studio AI 产品级架构设计文档，涵盖产品总体架构、项目/对象模型、统一 AI 内核、冒险创作、外部适配器和工作台交互。
- docs: 在 README 增加 AI 产品架构文档入口。
- PR #54 文档基线范围：当时仅新增 L0 架构文档与导航，未修改产品源码、Schema、MCP 接口或 Fabric 运行时；不代表后续任务卡能力已经实现。

## Studio Kernel v0.1 — 2026-11-30
- 新增稳定项目对象/关系契约、Capability Manifest/Call/Result 数据契约及 JSON Schema。
- 新增六个常驻核心组件、ModuleManifest、ModuleRegistry 与确定性依赖闭包解析。
- 新增 ProjectPatch 纯逻辑引擎：只读预览、六项强制安全前置条件、绑定精确预览的显式审批、原子内存提交、幂等、实际读回和受条件约束的回滚。
- 统一集成 PR #49 已合并 main，Merge Commit `569f855204c44dd704a00b83ce6eb32784e955c0`；Task Cards 1、2、4 保留为独立提交。
- 合并后 CI：Studio Kernel Contract Tests 87 项通过；V2.5 Engineering Acceptance 通过（26 项工作流策略断言、浏览器/源码导出、JDK 25 / Gradle 9.5.1 生成工程构建）。
- Minecraft 26.2 客户端实机验收、真实文件/数据库 Adapter、宿主身份认证和 ProjectPatch 持久化尚未完成。


## V2.5 — 开发快照
- 静态 3D 模型工作台、模型元素编辑与撤销。
- 主程序及 V1.9–V2.5 原始测试报告快照同步至本仓库。
- 本地历史、测试脚本及 CI 尚未完整迁入；真实 Fabric 运行尚未验收。

## V2.4
- 关联资源递归迁移、命名空间重映射与冲突检查。

## V2.3
- 基于共享材料标签的跨模组配方适配分析。

## V2.2
- JAR/ZIP 资源管理库、来源追踪及非破坏式修改。

## V2.1
- Fabric 构建及服务端启动验收框架（本地编译环境受限）。

## V2.0
- 蓝图调试器、断点和单步执行。

## Unreleased（初始建仓）
- 建仓骨架（源码待迁入）。
