import { useEffect, useRef, useState } from "react";
import type { PDFDocumentProxy, RenderTask } from "pdfjs-dist";
import "./report.css";

function save(file: Blob, filename: string) {
  const a = document.createElement("a");
  a.href = URL.createObjectURL(file);
  a.download = filename;
  a.click();
  setTimeout(() => URL.revokeObjectURL(a.href), 30000);
}

async function engine() {
  const [pdf, worker] = await Promise.all([
    import("pdfjs-dist"),
    import("pdfjs-dist/build/pdf.worker.min.mjs?url"),
  ]);
  pdf.GlobalWorkerOptions.workerSrc = worker.default;
  return pdf;
}

export function hasIndependentSigning(version?: string) {
  return version === "v4.0" || version === "v4.1" || version === "v4.2" || version === "v4.3";
}

type Props = { onPrepared?: () => void; onApply?: () => void; agreement?: boolean; reference: string; load: (signal: AbortSignal) => Promise<Response>; qrLoad?: () => Promise<Response> };

export function ReportActions({ onPrepared, onApply, reference, load, agreement = false, qrLoad }: Props) {
  const kind = agreement ? "agreement" : "report";
  const dialog = useRef<HTMLDialogElement>(null);
  const session = useRef<AbortController>();
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [qr, setQr] = useState<string>();
  const [generatingQr, setGeneratingQr] = useState(false);
  const [qrImage, setQrImage] = useState<Blob>();
  useEffect(() => {
    if (!qrImage) { setQr(undefined); return; }
    const url = URL.createObjectURL(qrImage);
    setQr(url);
    return () => URL.revokeObjectURL(url);
  }, [qrImage]);
  const [file, setFile] = useState<Blob>();
  const [nativePreview, setNativePreview] = useState<string>();
  const [doc, setDoc] = useState<PDFDocumentProxy>();
  const [title, setTitle] = useState("Loan Assessment Report");
  const filename = (agreement ? "Loan_Agreement_" : "Loan_Report_") + reference.replace(/[^a-z0-9_-]/gi, "_") + ".pdf";

  useEffect(() => () => session.current?.abort(), []);
  function close() {
    session.current?.abort();
    setDoc(undefined);
    setTitle("Loan Assessment Report");
    setFile(undefined);
    if (nativePreview) URL.revokeObjectURL(nativePreview);
    setNativePreview(undefined);
    setError("");
    setBusy(false);
    dialog.current?.close();
  }
  async function open(preview: boolean) {
    session.current?.abort();
    const controller = session.current = new AbortController();
    const { signal } = controller;
    setError("");
    setBusy(true);
    let fallbackUrl = "";
    if (preview && !dialog.current?.open) dialog.current?.showModal();
    let message = (agreement ? "Agreement" : "Report") + " unavailable. Check your session and try again.";
    try {
      const response = await load(signal);
      if (!agreement && response.status === 400) message = "Loan analysis is not yet available.";
      if (!response.ok || !response.headers.get("content-type")?.includes("application/pdf")) throw Error();
      const blob = await response.blob();
      const expected = response.headers.get("X-Content-SHA256");
      if (expected && globalThis.crypto?.subtle) {
        const hash = await crypto.subtle.digest("SHA-256", await blob.arrayBuffer());
        const actual = Array.from(new Uint8Array(hash), b => b.toString(16).padStart(2, "0")).join("");
        if (actual !== expected.toLowerCase()) {
          message = "PDF integrity check failed. Please try again.";
          throw Error();
        }
      }
      if (signal.aborted) return;
      onPrepared?.();
      if (!preview) return save(blob, filename);
      setFile(blob);
      const nativeUrl = URL.createObjectURL(blob);
      fallbackUrl = nativeUrl;
      setNativePreview(nativeUrl);
      message = "Preview unavailable. You can still download the PDF.";
      const [pdf, data] = await Promise.all([engine(), blob.arrayBuffer()]);
      if (signal.aborted) return;
      const task = pdf.getDocument({ data, isEvalSupported: false });
      signal.addEventListener("abort", () => { void task.destroy().catch(() => {}); }, { once: true });
      const result = await task.promise;
      if (!signal.aborted) setDoc(result);
      if (!agreement && !signal.aborted) {
        const metadata = await result.getMetadata().catch(() => null);
        const label = (metadata?.info as {Title?: string} | undefined)?.Title;
        if (label && !signal.aborted) setTitle(label);
      }
    } catch {
      if (!signal.aborted && !(preview && fallbackUrl)) setError(message);
    } finally {
      if (!signal.aborted) setBusy(false);
    }
  }
  const [expiry, setExpiry] = useState("");
  async function openQr() {
    if (!qrLoad || generatingQr) return;
    setError("");
    setGeneratingQr(true);
    try {
      const response = await qrLoad();
      if (!response.ok) throw Error();
      const until = Date.parse(response.headers.get("X-Token-Expiry") || "");
      setExpiry(Number.isFinite(until) ? new Date(until).toLocaleTimeString([], {hour:"2-digit",minute:"2-digit"}) : "");
      setQrImage(await response.blob());
    } catch { setError("The report QR code is unavailable right now."); }
    finally { setGeneratingQr(false); }
  }
  return <div className={qrLoad ? "la-actions report-mobile" : "la-actions"}>
    {onApply && <button type="button" onClick={onApply}>Apply Again</button>}
    <button type="button" disabled={busy} onClick={() => open(true)}>{onPrepared ? "Review loan agreement" : "Preview " + kind}</button>
    <button type="button" className="download-action" disabled={busy} onClick={() => open(false)}>{busy ? "Preparing…" : agreement ? "Download Agreement" : "Download Report"}</button>
    {qrLoad && <section className="mobile-share">
      <div className="share-heading">
        <div><strong>Scan to Verify on Mobile</strong><small>Check your report on another device</small></div>
        {!qr && <button type="button" disabled={busy || generatingQr} onClick={openQr}>{generatingQr ? "Generating…" : "＋ Generate QR Code"}</button>}
      </div>
      {qr ? <div className="share-code">
        <img src={qr} alt="Report verification QR code"/>
        <strong>Scan with your phone’s camera</strong>
        <small>{expiry ? "Link expires at " + expiry : "Link valid for up to 15 minutes"}</small>
        <button type="button" onClick={() => setQrImage(undefined)}>Hide QR Code</button>
      </div> : <div className="share-info"><strong>Cross-Device Access</strong>
        <ul><li>Scan the QR code with your phone’s camera.</li><li>Verify the report without signing in. Use Download Report above to save the PDF.</li><li>The verification link lasts up to 15 minutes.</li></ul>
      </div>}
    </section>}
    {error && !dialog.current?.open && <span role="alert">{error}</span>}
    <dialog ref={dialog} aria-label={agreement ? "Loan agreement" : "Loan assessment report"} onCancel={e => {e.preventDefault(); close();}}
      onKeyDown={e => e.stopPropagation()} className="la-report">
      <div className="la-frame">
        <header>
          <strong>Loan Advisor <small> / {agreement ? "Agreement" : title}</small></strong>
          <button type="button" disabled={!file} onClick={() => file && save(file, filename)}>Download PDF</button>
          <button type="button" onClick={close} aria-label={"Close " + kind}>✕</button>
        </header>
        {busy && <div role="status"><progress /> Preparing {kind}…</div>}
        {error && <div role="alert">{error} <button type="button" onClick={() => open(true)}>Retry</button></div>}
        {doc ? <Reader doc={doc} agreement={agreement}/> : nativePreview && (
          <iframe className="w-full min-h-[70vh] bg-white" title={agreement ? "Loan agreement PDF" : "Loan report PDF"} src={nativePreview} />
        )}
      </div>
    </dialog>
  </div>;
}

function Sheet({doc, n, width, thumb = false}: {doc: PDFDocumentProxy; n: number; width: number; thumb?: boolean}) {
  // Above normal page size only allocate backing stores for visible tiles.
  const tile = Math.floor(2048 / devicePixelRatio);
  const height = Math.ceil(width * 297 / 210);
  const columns = Math.ceil(width / tile);
  const rows = Math.ceil(height / tile);
  return <div className="la-sheet" aria-label={"Page " + n} style={{width,height}}>
    {Array.from({length:columns*rows}, (_,i)=>{
      const left = (i%columns)*tile;
      const top = Math.floor(i/columns)*tile;
      return <Tile key={i} doc={doc} n={n} width={width} left={left} top={top}
        w={Math.min(tile,width-left)} h={Math.min(tile,height-top)} lazy={thumb || i>0 || rows*columns>1} thumb={thumb}/>;
    })}
  </div>;
}

function Tile({doc,n,width,left,top,w,h,lazy,thumb}: {
  doc:PDFDocumentProxy; n:number; width:number; left:number; top:number;
  w:number; h:number; lazy:boolean; thumb:boolean;
}) {
  const ref = useRef<HTMLDivElement>(null);
  const [visible, show] = useState(!lazy);
  const [status, set] = useState("Rendering…");
  useEffect(() => {
    if (!lazy) { show(true); return; }
    const observer = new IntersectionObserver(([entry]) => show(entry.isIntersecting), {rootMargin:"150px"});
    observer.observe(ref.current!);
    return () => observer.disconnect();
  }, [lazy]);
  useEffect(() => {
    if (!visible || !width) return;
    const canvas = document.createElement("canvas");
    const host = ref.current!;
    let active = true;
    let task: RenderTask | undefined;
    set("Rendering…");
    doc.getPage(n).then(async page => {
      if (!active) return;
      const base = page.getViewport({scale:1});
      const scale = width / base.width;
      const viewport = page.getViewport({scale: scale * devicePixelRatio});
      canvas.width = Math.ceil(w * devicePixelRatio);
      canvas.height = Math.ceil(h * devicePixelRatio);
      canvas.style.width = w + "px";
      canvas.style.height = h + "px";
      task = page.render({canvas, viewport, transform:[1,0,0,1,-left*devicePixelRatio,-top*devicePixelRatio]});
      await task.promise;
      if (active) {
        host.append(canvas);
        set("");
      }
    }).catch(() => { if (active) set("Page unavailable"); });
    return () => {
      active = false;
      task?.cancel();
      canvas.remove();
      canvas.width = canvas.height = 0;
    };
  }, [doc, n, width, visible, left, top, w, h]);
  return <div style={{position:"absolute",left,top,width:w,height:h,overflow:"hidden"}}>
    <div ref={ref} style={{position:"absolute", inset:0}} />
    {status && visible && !thumb && <span role="status">{status}</span>}
  </div>;
}

function Reader({doc, agreement}: {doc: PDFDocumentProxy; agreement: boolean}) {
  const [uploads, setUploads] = useState<Record<string, {content: Uint8Array}>>({});
  useEffect(() => {
    if (!agreement) return;
    let active = true;
    doc.getAttachments().then(files => {
      if (active && files) setUploads(files);
    }).catch(() => { /* Original attachments remain available in the full PDF. */ });
    return () => { active = false; };
  }, [doc, agreement]);
  const [page, go] = useState(1);
  const [side, toggle] = useState(window.innerWidth > 760);
  const [fit, mode] = useState<"page"|"width"|"manual">("page");
  const [zoom, change] = useState(1);
  const [size, resize] = useState([0,0]);
  const [dimensions, measure] = useState([595,842]);
  const [full, expand] = useState(false);
  const stage = useRef<HTMLDivElement>(null);
  const rail = useRef<HTMLElement>(null);
  useEffect(() => {
    const box = stage.current!;
    const observer = new ResizeObserver(() => resize([box.clientWidth-32,box.clientHeight-32]));
    observer.observe(box);
    function update() { expand(!!document.fullscreenElement); }
    document.addEventListener("fullscreenchange",update);
    return () => { observer.disconnect(); document.removeEventListener("fullscreenchange",update); };
  }, []);
  useEffect(() => {
    let live = true;
    stage.current!.scrollTo(0,0);
    rail.current?.children[page-1]?.scrollIntoView({block:"nearest"});
    doc.getPage(page).then(p => {
      if (!live) return;
      const v = p.getViewport({scale: 96/72});
      measure([v.width,v.height]);
      for (const n of [page+1,page-1]) if (n>0 && n<=doc.numPages) void doc.getPage(n).catch(()=>{});
    }).catch(()=>{});
    return () => { live=false; };
  }, [doc,page,side]);
  const [w,h] = dimensions;
  const scale = fit==="manual" ? zoom : fit==="width" ? size[0]/w : Math.min(size[0]/w,size[1]/h);
  function adjust(mult: number) {
    change(Math.min(8, Math.max(.2,scale*mult)));
    mode("manual");
  }
  return <>
    <div className="la-tools" role="group" aria-label="PDF controls">
      <button type="button" aria-pressed={side} onClick={()=>toggle(!side)}>Thumbnails</button>
      {Object.keys(uploads).length > 0 && <select aria-label="Download attachment" value="" onChange={event => {
        const name = event.target.value;
        if (name && uploads[name]) save(new Blob([new Uint8Array(uploads[name].content)]), name);
      }}>
        <option value="">Attachments ({Object.keys(uploads).length})</option>
        {Object.keys(uploads).sort().map(name => <option key={name} value={name}>{name}</option>)}
      </select>}
      <button type="button" aria-label="Previous page" disabled={page===1} onClick={()=>go(page-1)}>‹</button>
      <select aria-label="Page number" value={page} onChange={e=>go(+e.target.value)}>
        {Array.from({length:doc.numPages},(_,i)=><option key={i} value={i+1}>{i+1} / {doc.numPages}</option>)}
      </select>
      <button type="button" aria-label="Next page" disabled={page===doc.numPages} onClick={()=>go(page+1)}>›</button>
      <button type="button" aria-label="Zoom out" disabled={scale<=.2} onClick={()=>adjust(.8)}>−</button>
      <output>{Math.round(scale*100)}%</output>
      <button type="button" aria-label="Zoom in" disabled={scale>=8} onClick={()=>adjust(1.25)}>+</button>
      <button type="button" aria-pressed={fit==="width"} onClick={()=>mode("width")}>Fit width</button>
      <button type="button" aria-pressed={fit==="page"} onClick={()=>mode("page")}>Fit page</button>
      <button type="button" onClick={e=>{
        const frame = e.currentTarget.closest<HTMLElement>(".la-frame")!;
        if (document.fullscreenElement) void document.exitFullscreen();
        else if (document.fullscreenEnabled) void frame.requestFullscreen().catch(()=>expand(!full));
        else expand(!full);
      }}>{full ? "Exit full screen" : "Full screen"}</button>
    </div>
    <div className="la-body" data-full={full}>
      {side && <aside ref={rail} aria-label="Pages">
        {Array.from({length:doc.numPages},(_,i)=><button type="button" key={i} aria-label={"Go to page "+(i+1)}
          aria-current={page===i+1} onClick={()=>{go(i+1); if(window.innerWidth<600) toggle(false);}}>
          <Sheet doc={doc} n={i+1} width={82} thumb/>{i+1}
        </button>)}
      </aside>}
      <div className="la-stage" ref={stage}>
        {scale>0 && <Sheet doc={doc} n={page} width={Math.floor(w*scale)}/>}
      </div>
    </div>
  </>;
}
