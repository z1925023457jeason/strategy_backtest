# -*- coding: utf-8 -*-
"""阶段14：把原型数据注入模板，生成单文件 results/prototype.html"""
import json, os

HERE = os.path.dirname(os.path.abspath(__file__))
tpl = open(os.path.join(HERE, "proto_template.html"), encoding="utf-8").read()
data = json.load(open(os.path.join(HERE, "results", "prototype_data.json"), encoding="utf-8"))
blob = json.dumps(data, ensure_ascii=False, separators=(",", ":"))
html = tpl.replace("__DATA_JSON__", blob)
dst = os.path.join(HERE, "results", "prototype.html")
open(dst, "w", encoding="utf-8").write(html)
print("saved", dst, round(os.path.getsize(dst) / 1024), "KB")
