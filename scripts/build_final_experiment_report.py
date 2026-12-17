"""Stage 5.4: read-only consolidation of four pinned Stage 5.3 summaries."""
from __future__ import annotations
import argparse,csv,hashlib,json,math,statistics as st
from pathlib import Path

SPECS = {
 "5.3a":("repeated","8e3bab3db40ada23a6005287c2a05795ae611f7d2c92fd1037511f1c8a723b3d","dfc0350b5772a78976c996150c3b2bb65477e7e9934cdfb09fcabb19a177a038","A B C2 D2".split(),4),
 "5.3b":("runtime","f3f4acbf5d9d124dc4a03b6c9ffe40b38ecd4d5c914dccb915101c16d58c1d5a","86c650ded101e430891a4115ae5a95b6ae41452f24abf10a55389d1acc4038a4","P0 P1 P2 P3".split(),4),
 "5.3c":("network","bd71d83c677c883a7873b643c80862ab95efcc8d05ad8971b4930c625d4bbf45","b617c88d3b478454c0293d0c41ec7bacb3cf88226f6e12880053ab841799e513","H_U H_A L_U L_A LD_U LD_A".split(),2),
 "5.3d":("cpu","28865b545afaff977256101117c53459e8d2f0686e8720c20fc5a50f38f4e86e","1f1e6f58fc21be569abddb15375793e78050354f5004aff6416a29cc2357b03a","C1_U C1_A C05_U C05_A C025_U C025_A".split(),2)
}
PLAN={
 "5.3a":"A B D2 C2;B C2 A D2;C2 D2 B A;D2 A C2 B",
 "5.3b":"P0 P1 P3 P2;P2 P3 P1 P0;P3 P0 P2 P1;P1 P2 P0 P3",
 "5.3c":"H_U H_A L_A L_U LD_U LD_A;LD_A LD_U L_U L_A H_A H_U",
 "5.3d":"C1_U C1_A C05_A C05_U C025_U C025_A;C025_A C025_U C05_U C05_A C1_A C1_U"
}
PRIMARY={
 "5.3a":"A_to_B A_to_C2 B_to_D2 C2_to_D2 A_to_D2".split(),
 "5.3b":"P0_to_P1 P1_to_P2 P2_to_P3 P0_to_P3".split(),
 "5.3c":"H_U_to_H_A L_U_to_L_A LD_U_to_LD_A".split(),
 "5.3d":"C1_U_to_C1_A C05_U_to_C05_A C025_U_to_C025_A".split()
}
def require(ok,msg):
    if not ok:raise ValueError(msg)
def sha(p):return hashlib.sha256(p.read_bytes()).hexdigest()
def read(p):return json.loads(p.read_text(encoding="utf-8-sig"))
def close(a,b):
    return (a is None and b is None) or (a is not None and b is not None and math.isclose(a,b,rel_tol=1e-10,abs_tol=1e-8))
def stats(values):
    v=[x for x in values if x is not None]
    return dict(n=len(v),mean=st.mean(v) if v else None,sd=st.stdev(v) if len(v)>1 else None,
                median=st.median(v) if v else None,min=min(v) if v else None,max=max(v) if v else None)
def verify_stats(a,b,msg):
    require(all(close(a[k],v) for k,v in b.items()),msg)
def audit(stage,s,m=None):
    name,_,mh,cases,blocks=SPECS[stage]
    design=[x.split() for x in PLAN[stage].split(";")]
    require(s["schema"]==1 and s["matrix_sha256"]==mh and s["design"]==design,stage+": design/hash")
    require(s["strict_comparability_pass"] is True and s["gates"] and all(v is True for v in s["gates"].values()),stage+": gates")
    runs=s["runs"];expected=[(i,p,c) for i,b in enumerate(design,1) for p,c in enumerate(b,1)]
    require(s["n_runs"]==len(expected)==len(runs) and len({r["run"] for r in runs})==len(runs),stage+": run count")
    require([(r["block"],r["position"],r["case"]) for r in runs]==expected,stage+": order")
    if m is not None:
        require(m["completed"] is True and m["source"]==s["source"],stage+": manifest/source")
        require([(r["block"],r["position"],r["case"],r["run"]) for r in m["runs"]]==[(r["block"],r["position"],r["case"],r["run"]) for r in runs],stage+": manifest runs")
        if stage!="5.3a": require(m["reference_sha256"]==s["reference_sha256"],stage+": reference")
        if stage in ("5.3c","5.3d"): require("restored_p3" in m,stage+": P3 restore")
        if stage in ("5.3c","5.3d"): require("restored_network" in m,stage+": network restore")
        if stage=="5.3d": require("restored_resources" in m,stage+": resources restore")
    for r in runs:
        require(r["frames"]==1502 and r["fixed_opportunities"]==21 and r["target_reid"]==917 and r["match_attempts"]==917,stage+": workload")
        require(r["matched"]+r["unmatched"]==r["match_attempts"],stage+": matched accounting")
        require(sum(r[k] for k in ("float32","int8","jpeg","defer"))==r["handoffs"]==r["accepted"]==r["transmissions"],stage+": handoff accounting")
        require(r["total_reid"]==r["source_reid"]+r["target_reid"],stage+": Re-ID")
        if "total_reid_including_jpeg" in r: require(r["total_reid_including_jpeg"]==r["total_reid"]+r["jpeg_receiver_reid"],stage+": JPEG")
    require(set(s["aggregate"])==set(cases),stage+": cases")
    by={(r["block"],r["case"]):r for r in runs}
    for case,agg in s["aggregate"].items():
        for k,v in agg.items():verify_stats(v,stats([r[k] for r in runs if r["case"]==case]),f"{stage}/{case}/{k}: aggregate")
    require(set(PRIMARY[stage]).issubset(s["pairs"]),stage+": missing comparisons")
    for pair,entry in s["pairs"].items():
        a,b=pair.split("_to_")
        require([p["block"] for p in entry["blocks"]]==list(range(1,blocks+1)),stage+": paired blocks")
        for p in entry["blocks"]:
            x,y=by[p["block"],a],by[p["block"],b]
            require((p["before_run"],p["after_run"])==(x["run"],y["run"]),stage+": paired IDs")
            for k,v in p["metrics"].items():
                u,w=x[k],y[k]
                exp=dict(before=u,after=w,delta=w-u if u is not None and w is not None else None,reduction_fraction=(u-w)/u if u and w is not None else None)
                require(all(close(v[i],j) for i,j in exp.items()),f"{stage}/{pair}/{k}: pair arithmetic")
            if pair in PRIMARY[stage]:
                require(all(not v["lost"] for v in p["identities"].values()),stage+": observed GT loss")
                if stage in ("5.3c","5.3d"):
                    c=p["common_route_costs"];require(c["same_route_set"] and c["common_accepted_routes"]==x["handoffs"]==y["handoffs"],stage+": routes")
        for k,v in entry["summaries"].items():
            ds=[p["metrics"][k]["delta"] for p in entry["blocks"]]
            rs=[p["metrics"][k]["reduction_fraction"] for p in entry["blocks"]]
            verify_stats(v["delta"],stats(ds),stage+": paired delta")
            if any(z is not None for z in rs):verify_stats(v["reduction_fraction"],stats(rs),stage+": paired reduction")
            else:require(v["reduction_fraction"] is None,stage+": zero denominator")
    if stage=="5.3d":
        sel=[o for o in s["observed_per_run"] if o["case"]=="C025_A"]
        require(len(sel)==2 and all(o["jpeg_receiver_reid"]>0 and o["modes"]["jpeg"]==o["jpeg_receiver_reid"]==o["reasons"]["source_overloaded_offload"] for o in sel),stage+": JPEG evidence")
    return True

def discover(root,allow_missing=False):
    matrices={sha(p):p for p in root.rglob("matrix*.json") if p.is_file()}
    summaries={};provenance=[];previous=None
    for stage,(name,h,mh,cases,blocks) in SPECS.items():
        filename=name+"_ablation_summary.json"
        found=sorted(p for p in root.rglob(filename) if sha(p)==h)
        require(found,f"{stage}: pinned summary not found: {filename} SHA256 {h}")
        src=found[0];s=read(src);mp=matrices.get(mh)
        if previous is not None:require(s["reference_sha256"]==previous,stage+": broken matrix chain")
        require(mp is not None or allow_missing,f"{stage}: pinned matrix missing: {mh}")
        audit(stage,s,read(mp) if mp else None)
        summaries[stage]=s
        provenance.append(dict(stage=stage,summary_file=src.relative_to(root).as_posix(),summary_sha256=h,matrix_sha256=mh,
          matrix_file=mp.relative_to(root).as_posix() if mp else None,matrix_verified=bool(mp),n_runs=s["n_runs"],source=s["source"]))
        previous=mh
    require(len({r["run"] for s in summaries.values() for r in s["runs"]})==56,"run IDs overlap")
    return summaries,provenance

def csv_write(path,rows):
    fields=list(dict.fromkeys(k for r in rows for k in r))
    with path.open("w",encoding="utf-8-sig",newline="") as f:
        w=csv.DictWriter(f,fieldnames=fields);w.writeheader();w.writerows(rows)
def mean(s,stage,c,k):return s[stage]["aggregate"][c][k]["mean"]
def pct(s,stage,pair,k):return 100*s[stage]["pairs"][pair]["summaries"][k]["reduction_fraction"]["mean"]
def val(x,d=2):return "—" if x is None else f"{x:,.{d}f}"
def table(s,stage,metrics):
    lines=["| Case | "+" | ".join(label for _,label,_,_ in metrics)+" |","|---|"+"---:|"*len(metrics)]
    for c in SPECS[stage][3]:
        lines.append("| "+c+" | "+" | ".join(val(mean(s,stage,c,k)*scale,dp) for k,_,scale,dp in metrics)+" |")
    return "\n".join(lines)

def report(s,prov):
    p=lambda a,b,k:f"{pct(s,a,b,k):.2f}%"
    def t(stage,columns):return table(s,stage,columns)
    lines=["# MultiEdge-CVT — Stage 5.4 實驗成果彙整",
       "## 實驗範圍與稽核",
       "56 次執行（16 + 16 + 12 + 12），皆為 S02 145–195 s 同一開發影片區間。c007 → c006/c009，每 Run 處理 1,502 Frames，917 次 Target Local Re-ID / match requests，21 個固定 GT opportunities。不是 56 段獨立影片，也不是留出測試。",
       "四階段原 Summary 的 strict comparability gates 均通過；本工具重新計算每組統計與配對差異，核對 Summary SHA-256、manifest chain 與可取得的矩陣。未重新執行原始 tracking/GT 評估。",
       "| 階段 | Runs | Matrix 檢查 |","|---|---:|---|"]
    # Keep the Markdown table contiguous.
    audit_table=["| 階段 | Runs | Matrix 檢查 |","|---|---:|---|"]+[f"| {r['stage']} | {r['n_runs']} | {'實體檔 SHA-256 通過' if r['matrix_verified'] else '未提供；僅有 Summary 記錄的 hash'} |" for r in prov]
    lines=lines[:-2]+["\n".join(audit_table)]
    lines += [
       "## 1. 攝影機選擇與預測式共享（5.3a）",
       "A=Broadcast/Fixed；B=Active/Fixed；C2=Broadcast/Predictive v2；D2=Active/Predictive v2。各 4 次，正常網路、T2、Source reuse 與 Resource cache 均 ON。A 已含 runtime 最佳化，不是完全未最佳化系統。",
       t("5.3a",[("handoffs","Handoff",1,0),("source_reid","Source Re-ID",1,0),("http_body_bytes","Body bytes",1,0),("adapter_wall_s","Wall s",1,2),("verified_first","GT first",1,0),("verified_any","GT any",1,0)]),
       f"- A→B：Handoff 減少 {p('5.3a','A_to_B','handoffs')}；因已有群組重用，Source Re-ID 次數不變。\n- A→C2：Handoff 減少 {p('5.3a','A_to_C2','handoffs')}。\n- A→D2：Handoff 減少 **{p('5.3a','A_to_D2','handoffs')}**；Source Re-ID 減少 **{p('5.3a','A_to_D2','source_reid')}**；HTTP body 減少 **{p('5.3a','A_to_D2','http_body_bytes')}**；wall time 減少 {p('5.3a','A_to_D2','adapter_wall_s')}。D2 的平均 wall time 並未比 C2 更短。\n- GT any 7/21→8/21，GT first 皆 2/21；未損失原先驗證正確的身份。",
       "![5.3a](figures/01_selection_schedule.png)",
       "## 2. Runtime 最佳化（5.3b）",
       "固定 D2；各 4 次。P0=Auto/Reuse OFF/Cache OFF；P1=Auto/Reuse ON/Cache OFF；P2=Auto/Reuse ON/Cache ON；P3=T2/Reuse ON/Cache ON。正常網路；不是 A 的相同基準。",
       t("5.3b",[("source_reid","Source Re-ID",1,0),("resource_fetches","Resource fetches",1,2),("adapter_wall_s","Wall s",1,2),("adapter_fps","FPS",1,2),("host_rpc_p95_ms","Host RPC P95 ms",1,2)]),
       f"- P0→P1：Source Re-ID 減少 **{p('5.3b','P0_to_P1','source_reid')}**。\n- P1→P2：Resource fetches 減少 **{p('5.3b','P1_to_P2','resource_fetches')}**；wall time 僅減少 {p('5.3b','P1_to_P2','adapter_wall_s')}，無法宣稱明顯整體加速。\n- P2→P3：wall time 減少 **{p('5.3b','P2_to_P3','adapter_wall_s')}**。\n- P0→P3：wall time 減少 **{p('5.3b','P0_to_P3','adapter_wall_s')}**；Host RPC P95 減少 {p('5.3b','P0_to_P3','host_rpc_p95_ms')}。Handoff 250、741,365 B、GT 2/21 first、8/21 any 不變。",
       "![5.3b](figures/02_runtime.png)",
       "## 3. 網路資源與自適應共享（5.3c）",
       "固定 D2/T2、Source reuse ON、Resource cache OFF。僅 c007 egress 受限。U=頻寬未知；A=策略取得 configured cap，非即時估算可用頻寬。H=30 Mbps，L=2 Mbps，LD=2 Mbps+20 ms egress delay，皆 0% loss。各 2 次。",
       t("5.3c",[("float32","Float32",1,0),("int8","Int8",1,0),("http_body_bytes","Body bytes",1,0),("peer_http_rtt_mean_ms","Peer RTT ms",1,2),("adapter_wall_s","Wall s",1,2),("matched","Matched requests",1,0)]),
       f"- L_U→L_A 與 LD_U→LD_A：250 次 Float32 全切換 Int8，body 減少 **{p('5.3c','L_U_to_L_A','http_body_bytes')}**（741,365→236,561 B）；250 次 accepted、GT first 2/21、any 8/21 不變，但 matched requests 313→312，不可宣稱所有 matching 相同。\n- 2 Mbps 無額外 delay：Peer HTTP RTT mean 減少 {p('5.3c','L_U_to_L_A','peer_http_rtt_mean_ms')}；有 20 ms delay：減少 {p('5.3c','LD_U_to_LD_A','peer_http_rtt_mean_ms')}。\n- 30 Mbps 仍使用 Float32。",
       "![5.3c](figures/03_bandwidth.png)",
       "## 4. CPU 資源與運算卸載（5.3d）",
       "固定 30 Mbps c007 egress（0 ms 額外 delay、0% loss）、D2/T2、Source reuse ON、Resource cache OFF。C1/C05/C025 分別為 c007 1/0.5/0.25 core；receiver 1 core、每 Edge 512 MiB。U/A 同 5.3c。各 2 次。",
       t("5.3d",[("jpeg","JPEG",1,1),("source_reid","Source Re-ID",1,1),("c007_usage_usec","CPU seconds",1e-6,2),("c007_throttled_period_fraction","Throttled periods %",100,2),("adapter_wall_s","Wall s",1,2),("http_body_bytes","Body bytes",1,0)]),
       f"- C025_A 兩次分別觸發 8、3 次 JPEG，共 11/500 Handoff（2.2%）；全部原因為 source_overloaded_offload，且 receiver JPEG Re-ID 計數相符。C025_U 皆 Float32。不是強制模式。\n- C025_U→C025_A：c007 累積 CPU 使用時間減少 **{p('5.3d','C025_U_to_C025_A','c007_usage_usec')}**；wall time 減少 **{p('5.3d','C025_U_to_C025_A','adapter_wall_s')}**；Host RPC P95 減少 {p('5.3d','C025_U_to_C025_A','host_rpc_p95_ms')}。兩配對 wall time 各下降 9.58%、0.60%，有波動。\n- 代價：HTTP body 增加 **{-pct(s,'5.3d','C025_U_to_C025_A','http_body_bytes'):.2f}%**；Source Re-ID 130→127.5，JPEG Receiver Re-ID 0→5.5，含 JPEG 的總 Re-ID 1047→1050。目的是降低來源端運算負荷，不是減少全系統推論次數。\n- GT first/any 維持 2/21、8/21；250 accepted。",
       "![5.3d](figures/04_cpu_offload.png)",
       "## 5. 報告結論與限制",
       "三項技術貢獻：時空攝影機選擇與預測式共享減少不必要的 Handoff；群組內特徵重用、資源資訊快取及 CPU 推論配置降低處理成本；自適應共享在低頻寬時量化特徵，在來源端 CPU 壓力較高且接收端符合條件時，以 JPEG 將共享特徵提取轉移至接收端。JPEG 增加傳輸量，是網路及運算資源的取捨。",
       "- Defer 有策略及 smoke tests 驗證，但四個實際消融未觸發，不能稱為實際追蹤結果。\n- GT first/any 為固定 opportunities 的驗證下界，不是完整 MTMC accuracy/IDF1；accepted 只代表傳輸受理。\n- 各階段 baseline、cache、netem、CPU 配額設定不同，改善率不可直接相加或相乘。\n- Wall time 為 after-preflight adapter wall time；Peer HTTP RTT 不是純傳播延遲；body bytes 不包含完整 wire bytes/monitoring。\n- CPU 使用時間含 tracking subprocess 周邊容器活動，與 adapter timing scope 不同；throttled periods 是被限流週期比例，不是 CPU 使用率。\n- 百分比為逐 block 相對變化平均；可能與平均值相除不同。圖中範圍為觀察到的 min–max，不是信賴區間；無獨立 holdout 或統計顯著性結論。",
       "## 6. 證據來源",
       "case_metrics.csv：各 Case n/mean/SD/min/max/median；paired_metrics.csv：每 block 原值、差值與相對變化；pair_summary.csv：配對聚合；run_metrics.csv：56 筆 run；provenance.json：Summary/Matrix hash、source fingerprint 與實體檔案檢查狀態。保留所有原始 Run、GT 檔、矩陣及程式，本彙整不能取代原始資料。",
    ]
    return "\n\n".join(lines)+"\n"

def figures(s,out):
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    import numpy as np
    plt.rcParams.update({"font.family":"DejaVu Sans","font.size":11,"axes.spines.top":False,"axes.spines.right":False,"axes.labelcolor":"#344054","text.color":"#172b40","axes.titleweight":"bold","svg.fonttype":"none","figure.facecolor":"white"})
    colors=["#8298ad","#267c86","#d79443","#125764"]
    def start(title,subtitle,ncols=2,nrows=2):
        fig,axes=plt.subplots(nrows,ncols,figsize=(12,7.4 if nrows==2 else 4.4))
        fig.text(.06,.96,title,fontsize=20,weight="bold",va="top")
        fig.text(.06,.904,subtitle,fontsize=10.5,color="#526579",va="top")
        fig.subplots_adjust(left=.08,right=.96,bottom=.14,top=.81,wspace=.34,hspace=.60)
        return fig,axes.flatten()
    def bar(ax,stage,cases,k,title,unit,scale=1,fmt=".0f",palette=None,labels=None):
        a=[s[stage]["aggregate"][c][k] for c in cases];y=np.array([v["mean"]*scale for v in a]);lo=y-np.array([v["min"]*scale for v in a]);hi=np.array([v["max"]*scale for v in a])-y
        x=np.arange(len(y));ax.bar(x,y,width=.62,color=palette or colors[:len(y)],zorder=3)
        ax.errorbar(x,y,yerr=[np.maximum(lo,0),np.maximum(hi,0)],fmt="none",color="#334155",capsize=3,lw=1,zorder=4)
        ax.set_title(title,loc="left",fontsize=12,pad=10);ax.set_ylabel(unit);ax.set_xticks(x,labels or cases,fontsize=10)
        top=max(float(max(y+hi)),1);ax.set_ylim(0,top*1.28)
        for i,z in enumerate(y):ax.text(i,z+hi[i]+top*.035,format(z,fmt),ha="center",fontsize=10,weight="bold")
        ax.grid(axis="y",alpha=.20,zorder=0);ax.set_axisbelow(True)
    def finish(fig,stem,note):
        fig.text(.06,.035,note,fontsize=9,color="#526579",va="bottom",wrap=True)
        for ext in ("png","svg"):fig.savefig(out/(stem+"."+ext),dpi=180)
        plt.close(fig)
    fig,ax=start("Camera selection + predictive scheduling","Stage 5.3a | 4 repeats per case · same S02 development clip · runtime optimizations ON")
    c=SPECS["5.3a"][3]
    bar(ax[0],"5.3a",c,"handoffs","Handoff attempts","count")
    bar(ax[1],"5.3a",c,"source_reid","Source Re-ID extractions","count")
    bar(ax[2],"5.3a",c,"http_body_bytes","Handoff HTTP body","kB (decimal)",.001,".1f")
    bar(ax[3],"5.3a",c,"adapter_wall_s","Adapter wall time","seconds",1,".1f")
    finish(fig,"01_selection_schedule","A: broadcast/fixed; B: active/fixed; C2: broadcast/predictive v2; D2: active/predictive v2. Bars = means; whiskers = observed min–max.")
    fig,ax=start("Runtime optimization under fixed D2","Stage 5.3b | 4 repeats per case · same dispatch routes/workload")
    c=SPECS["5.3b"][3]
    bar(ax[0],"5.3b",c,"source_reid","Source Re-ID extractions","count")
    bar(ax[1],"5.3b",c,"resource_fetches","Resource fetches","count",1,".1f")
    bar(ax[2],"5.3b",c,"adapter_wall_s","Adapter wall time","seconds",1,".1f")
    bar(ax[3],"5.3b",c,"host_rpc_p95_ms","Host RPC P95 (per-run mean)","ms",1,".1f")
    finish(fig,"02_runtime","P0 auto/off/off; P1 auto/on/off; P2 auto/on/on; P3 T2/on/on (OpenVINO/reuse/cache). Whiskers = observed min–max.")
    fig,ax=start("Bandwidth-aware representation selection","Stage 5.3c | 2 repeats per case · D2, T2, reuse ON, resource cache OFF")
    c=SPECS["5.3c"][3];pal=["#8298ad","#267c86"]*3
    bar(ax[0],"5.3c",c,"http_body_bytes","Handoff HTTP body","kB (decimal)",.001,".1f",pal)
    bar(ax[1],"5.3c",c,"int8","Int8 transmissions","count",1,".0f",pal)
    bar(ax[2],"5.3c",c,"peer_http_rtt_mean_ms","Peer HTTP RTT (mean)","ms",1,".1f",pal)
    bar(ax[3],"5.3c",c,"adapter_wall_s","Adapter wall time","seconds",1,".1f",pal)
    finish(fig,"03_bandwidth","H = 30 Mbps; L = 2 Mbps; LD = 2 Mbps + 20 ms source egress delay. U = unknown; A = configured cap supplied. Whiskers = observed min–max.")
    fig,ax=start("CPU-limited source: adaptive JPEG offload","Stage 5.3d | 2 repeats per case · 30 Mbps source egress · identical D2 workload")
    c=SPECS["5.3d"][3];labels=["1 U","1 A","0.5 U","0.5 A","0.25 U","0.25 A"]
    bar(ax[0],"5.3d",c,"c007_throttled_period_fraction","Source throttled periods","%",100,".1f",pal,labels)
    bar(ax[1],"5.3d",c,"jpeg","JPEG transmissions","count",1,".1f",pal,labels)
    bar(ax[2],"5.3d",["C025_U","C025_A"],"c007_usage_usec","0.25 core: source CPU usage","CPU seconds",1e-6,".2f",pal[:2],["Unknown","Aware"])
    bar(ax[3],"5.3d",["C025_U","C025_A"],"http_body_bytes","0.25 core: HTTP body cost","kB (decimal)",.001,".1f",pal[:2],["Unknown","Aware"])
    finish(fig,"04_cpu_offload","U = bandwidth unknown; A = configured 30 Mbps supplied. JPEG counts: 8 and 3 in C025_A. Whiskers = observed min–max, not confidence intervals.")

def build(s,prov,out):
    out.mkdir(parents=True,exist_ok=False)
    (out/"figures").mkdir()
    (out/"final_experiment_report.md").write_text(report(s,prov),encoding="utf-8")
    (out/"provenance.json").write_text(json.dumps(dict(total_runs=56,all_manifests_verified=all(r["matrix_verified"] for r in prov),stages=prov),indent=2),encoding="utf-8")
    csv_write(out/"run_metrics.csv",[dict(stage=k,**r) for k,v in s.items() for r in v["runs"]])
    csv_write(out/"case_metrics.csv",[dict(stage=k,case=c,metric=m,**a) for k,v in s.items() for c,ms in v["aggregate"].items() for m,a in ms.items()])
    csv_write(out/"paired_metrics.csv",[dict(stage=k,comparison=c,block=b["block"],before_run=b["before_run"],after_run=b["after_run"],metric=m,**v) for k,z in s.items() for c,q in z["pairs"].items() for b in q["blocks"] for m,v in b["metrics"].items()])
    csv_write(out/"pair_summary.csv",[dict(stage=k,comparison=c,metric=m,stat=stat,**a) for k,z in s.items() for c,q in z["pairs"].items() for m,v in q["summaries"].items() for stat,a in v.items() if a is not None])
    figures(s,out/"figures")
    print(f"[OK] 56 runs reconciled; manifests verified {sum(r['matrix_verified'] for r in prov)}/4")
    print("Saved:",out)

def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--results-root",type=Path,required=True)
    p.add_argument("--output",type=Path,required=True)
    p.add_argument("--allow-missing-manifests",action="store_true",help="preview ONLY; mark missing matrices, never use as final audit")
    a=p.parse_args()
    require(a.results_root.is_dir(),"results root not found")
    require(not a.output.exists(),"output already exists")
    s,prov=discover(a.results_root.resolve(),a.allow_missing_manifests)
    for r in prov:print(r["stage"],r["n_runs"],"matrix verified" if r["matrix_verified"] else "matrix missing (preview)")
    build(s,prov,a.output.resolve())
if __name__=="__main__":main()
