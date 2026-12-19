(() => {
    "use strict";
    let theme = null;
    try {
        const saved = localStorage.getItem("loki-theme");
        if (saved === "dark" || saved === "light") theme = saved;
    } catch {}
    if (!theme && window.matchMedia("(prefers-color-scheme: dark)").matches) {
        theme = "dark";
    }
    const resolved = theme === "dark" ? "dark" : "light";
    document.documentElement.dataset.theme = resolved;
    const meta = document.querySelector('meta[name="theme-color"]');
    if (meta) meta.setAttribute("content", resolved === "dark" ? "#161512" : "#f4efe3");
})();
