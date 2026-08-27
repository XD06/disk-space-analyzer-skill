$ErrorActionPreference = "Continue"
# 重新生成 C 盘完整分析（全深度扫描 + 建议 + 计划 + 报告 + 结论）
$skill  = "C:\Users\dsk\.agents\skills\Disk Space Analyzer"
$out    = "C:\Users\dsk\C盘分析"
python "$skill\scripts\scan.py" --drive C --out-dir $out
python "$skill\scripts\inject_recommendations.py" "$out\scan_data.json"
python "$skill\scripts\plan_cleanup.py" "$out\scan_data.json" --output "$out\cleanup_plan.json"
python "$skill\scripts\build_report.py" "$out\scan_data.json" --output "$out\report.html"
python "$skill\scripts\summarize.py" "$out\scan_data.json"
