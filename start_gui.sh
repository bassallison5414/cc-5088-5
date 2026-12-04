#!/usr/bin/env bash
# 独立图形入口：双击或在终端运行即可打开栖地演替 GUI。
cd "$(dirname "$0")"
exec python3 -m habitat_succession.gui
