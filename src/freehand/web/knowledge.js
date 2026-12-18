// Registry navigation stays inside a script-free frame. The browser never sends a database path.
(() => {
  const open = $("knowledge-open"), dialog = $("knowledge-dialog"), close = $("knowledge-close");
  const frame = $("knowledge-frame"), status = $("knowledge-status");
  const scope = "/api/knowledge/";
  let active = null;
  open.prepend(icon("overview"));
  close.append(icon("close"));

  async function refresh(load) {
    clearTimeout(load.timer);
    try {
      const data = await api(`/api/ticket?${new URLSearchParams({ scope, held: load.ticket })}`);
      if (active !== load || !dialog.open) return;
      if (load.ticket !== data.ticket) {
        frame.src = `${scope}${encodeURIComponent(data.ticket)}/`;
        load.ticket = data.ticket;
      }
      status.hidden = true;
      frame.hidden = false;
      load.timer = setTimeout(() => refresh(load), data.expires_in * 500);
    } catch (error) {
      if (active !== load || !dialog.open) return;
      status.hidden = false;
      status.textContent = error.code === "knowledge_unconfigured"
        ? "Chưa gắn kho tri thức. Khởi động Freehand với kho SQLite và namespace cần xem:\n\n"
          + "freehand web --knowledge-db /path/to/project.sqlite --knowledge-namespace default"
        : "Không tải được Knowledge Workbench. Đóng rồi mở lại để thử lại.";
    }
  }

  open.addEventListener("click", () => {
    if (dialog.open) return;
    status.hidden = false;
    status.textContent = "Đang mở kho tri thức…";
    dialog.showModal();
    active = { ticket: "", timer: null };
    void refresh(active);
  });
  close.addEventListener("click", () => dialog.close());
  dialog.addEventListener("close", () => {
    clearTimeout(active?.timer);
    active = null;
    frame.hidden = true;
    frame.removeAttribute("src");
  });
})();
