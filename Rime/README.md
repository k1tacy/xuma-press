# 教案版徐码：Rime 补丁

本目录是 [徐码简体入门](../README.md) 使用的方案补丁，基于 [forfudan/xuma 的 20230915 版](https://github.com/forfudan/xuma/tree/5ec930582ff46c562508f5747250a69dee229bbf/schema)。安装时先放入上游方案，再加本目录的补丁，见 [第 2 课](../教程/02-准备.md#安装)。在输入法里显示为「尔雅·徐码·教案版」，方案 ID 仍是 `xuma_forfudan`。

## 改了什么

- 默认开启「四码重码让位」。只在列入规则表的四码重码组里调整顺序：高频字留在原有三简首选，完整输入四码时，把首位留给原本没有首选打法的同码字。比如 `gok` 首选「副」，`gokl` 首选「融」，「副」仍可从 `gokl` 的候选选出。
- 不覆盖已占用的三码位，不修改拆分、全码或原有简码，不复制上游词库。标点二简沿用上游设置。
- 想恢复四码原有顺序，在输入法的方案菜单选择「原四码顺序」。上游已有的「全码后置」（`Ctrl+Shift+H`）是另一个开关，作用范围更广；按教案练习时让它保持在「原始排序」。

## 怎么维护

- `xuma_forfudan.custom.yaml` 注册默认开关和候选过滤器；`lua/` 下的过滤器在上游筛选常用字之后、繁简转换之前，只对指定的精确四码候选生效。
- 让位表按本仓库的字频生成。取 GB2312 同全码组按字频排序，要求最高频字原来就是四码首选、恰以全码前三位作首选且没有一简或二简，同时次高频字没有任何首选打法。不满足条件的组维持原样，以免让一个需选重的字取代另一个。
- 更换词库或字频时，先运行 `python 工具/build_data.py --rime-dir <上游方案目录> --refresh-collisions`，检查规则表和统计的差异，再用 `python 工具/check_docs.py --rime-dir <上游方案目录>` 核对教程。另见 [统计口径](../数据/统计.md)。
- 在 Windows 上可用小狼毫的 librime 实测。以下命令在临时目录部署，不修改正在使用的输入法配置；安装路径不同可加 `--dll` 和 `--rime-dir`：

  ```sh
  python 工具/test_rime.py --overlay Rime --check-collisions Rime/lua/xuma_press_collisions.lua --matrix --check-punctuation
  ```
