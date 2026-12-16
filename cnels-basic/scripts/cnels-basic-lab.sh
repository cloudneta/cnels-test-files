
def main():
    cache = preflight()
    mode = sys.argv[1]
    if mode == "prepare":
        set_stage("chart download and local render")
        charts = chart_files(cache)
        ns(LLM)
        ns(MON)
        set_stage("GuideLLM client + tokenizer preflight on CPU")
        guide_prep()
        set_stage("Prometheus and Grafana")
        install(charts["monitoring"])
        monitor_vllm()
        return
    if mode in ("serve", "gpu-tools"):
        charts = chart_files(cache)
        if mode == "serve":
            set_stage("one g6.xlarge GPU node")
            gpu_group()
        set_stage("GPU device plugin")
        gpu_plugin(charts["cnels-nvdp"])
        set_stage("DCGM Exporter")
        install(charts["dcgm-exporter"])
        if mode == "gpu-tools":
            return
        set_stage("vLLM + Open WebUI")
        serving()
    set_stage("Prometheus metrics and Grafana dashboard")
    with forward(service_for_port(9090),9090) as prom:
        panels = wait_for("vLLM/DCGM scrape",lambda:choose_panels(prom),210)
        if mode in ("serve", "dashboard"):
            with forward("monitoring-grafana",80) as grafana:
                publish_dashboard(grafana,panels)
        else:
            benchmarks(prom,panels)
            results = Path.home() / "cnels-basic-results"
            results.mkdir(exist_ok=True)
            comparison = results / "latest-comparison.json"
            save(comparison, json.loads((out / "comparison.json").read_text()))
            note("비교 결과 " + str(comparison))


def stopped(signum, frame):
    raise KeyboardInterrupt("signal "+str(signum))

def diagnose():
    for namespace in (LLM,MON,"kube-system"):
        for args,filename in [(("get","pods","-o","wide"),"pods"),(("get","events","--field-selector","type=Warning","--sort-by=.lastTimestamp"),"warnings")]:
            try:
                (out/(namespace+"-"+filename+".txt")).write_text(k("-n",namespace,*args,timeout=12)[-12000:])
            except Exception:
                pass
    if stage in ("vLLM + Open WebUI", "Prometheus metrics and Grafana dashboard") or stage.startswith("GuideLLM concurrency"):
        for name in ("vllm","open-webui"):
            for previous in (False,True):
                args = ["--previous"] if previous else []
                try:
                    tail = k("-n",LLM,"logs","deployment/"+name,"--tail=60",*args,timeout=8)
                    (out/(name+("-previous" if previous else "")+".log")).write_text(tail)
                except Exception:
                    pass
    try:
        group = aws("eks","describe-nodegroup","--cluster-name",CLUSTER,"--nodegroup-name",GPU)["nodegroup"]
        save(out/"gpu-status.json",{key:group.get(key) for key in ["status","health","scalingConfig"]})
    except Exception:
        pass

def entrypoint():
    signal.signal(signal.SIGTERM,stopped)
    succeeded = False
    try:
        main()
        succeeded = True
        note("RESULT=PASS")
    except (Exception,KeyboardInterrupt) as exc:
        note("RESULT=FAIL | "+stage+" | "+str(exc))
        if target_ok:
            diagnose()
    finally:
        if succeeded:
            shutil.rmtree(out)
        else:
            print("진단 로그 " + str(out), flush=True)
    return 0 if succeeded else 1

if __name__ == "__main__":
    sys.exit(entrypoint())
CNELS_PY
