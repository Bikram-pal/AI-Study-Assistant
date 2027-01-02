// ==========================================
// UI SHELL — HOVER-EXPAND SIDEBAR, ICONS,
// MOBILE DRAWER & SETTINGS
// ==========================================

(function () {
    let collapseTimer = null;

    function refreshIcons() {
        if (window.lucide && typeof window.lucide.createIcons === "function") {
            try {
                window.lucide.createIcons();
            } catch (_) {
                // Gracefully ignore icon rendering errors.
            }
        }
    }

    function setActiveNav(pageId) {
        document.querySelectorAll(".app-sidebar .nav-item[data-page]").forEach((btn) => {
            btn.classList.toggle("active", btn.dataset.page === pageId);
        });
    }

    function closeMobileNav() {
        document.getElementById("appSidebar")?.classList.remove("mobile-open");
        document.getElementById("navBackdrop")?.classList.remove("visible");
    }

    function openMobileNav() {
        document.getElementById("appSidebar")?.classList.add("mobile-open");
        document.getElementById("navBackdrop")?.classList.add("visible");
    }

    function setupHoverSidebar() {
        const sidebar = document.getElementById("appSidebar");
        if (!sidebar) return;

        const isDesktop = () => !window.matchMedia("(max-width: 960px)").matches;

        sidebar.addEventListener("mouseenter", () => {
            if (!isDesktop()) return;
            window.clearTimeout(collapseTimer);
            sidebar.classList.add("is-expanded");
        });

        sidebar.addEventListener("mouseleave", () => {
            if (!isDesktop()) return;
            window.clearTimeout(collapseTimer);
            // Small delay prevents accidental flicker when cursor brushes edge.
            collapseTimer = window.setTimeout(() => {
                sidebar.classList.remove("is-expanded");
            }, 130);
        });

        document.getElementById("mobileMenuBtn")?.addEventListener("click", openMobileNav);
        document.getElementById("navBackdrop")?.addEventListener("click", closeMobileNav);

        window.addEventListener("resize", () => {
            if (isDesktop()) closeMobileNav();
        });
    }

    function setupSettings() {
        const compactToggle = document.getElementById("settingCompactMode");
        const savedCompact = localStorage.getItem("studyai_compact_mode") === "1";
        if (savedCompact) {
            document.body.classList.add("compact-mode");
            if (compactToggle) compactToggle.checked = true;
        }
        compactToggle?.addEventListener("change", () => {
            const on = compactToggle.checked;
            document.body.classList.toggle("compact-mode", on);
            localStorage.setItem("studyai_compact_mode", on ? "1" : "0");
        });

        const modeSelect = document.getElementById("settingDefaultMode");
        const savedMode = localStorage.getItem("studyai_default_ws_mode") || "both";
        if (modeSelect) {
            modeSelect.value = savedMode;
            modeSelect.addEventListener("change", () => {
                localStorage.setItem("studyai_default_ws_mode", modeSelect.value);
            });
        }
    }

    // Wrap global showPage() so active nav highlighting, mobile drawer close,
    // and dashboard refreshes happen cleanly without modifying script.js.
    function wrapShowPage() {
        const originalShowPage = window.showPage;
        window.showPage = function (pageId) {
            if (typeof originalShowPage === "function") {
                originalShowPage(pageId);
            } else {
                document.querySelectorAll(".page").forEach((p) => p.classList.remove("active"));
                document.getElementById(pageId)?.classList.add("active");
            }
            setActiveNav(pageId);
            closeMobileNav();

            if ((pageId === "home" || pageId === "profile") && typeof window.loadDashboardSummary === "function") {
                window.loadDashboardSummary();
            }
            refreshIcons();
        };
    }

    window.refreshIcons = refreshIcons;
    window.navigateToPage = function (pageId) {
        if (typeof window.showPage === "function") {
            window.showPage(pageId);
        }
    };

    document.addEventListener("DOMContentLoaded", () => {
        wrapShowPage();
        setupHoverSidebar();
        setupSettings();
        setActiveNav("home");
        refreshIcons();
    });
})();
