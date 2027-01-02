// ==========================================
// AI STUDY ASSISTANT AUTHENTICATION
// Flask handles authentication securely
// ==========================================

function initAuthIcons() {
    if (window.lucide && typeof window.lucide.createIcons === "function") {
        window.lucide.createIcons();
    }
}

function setAuthStatus(message, isError = false) {
    const status = document.getElementById("authStatus");
    if (!status) return;
    status.textContent = message || "";
    status.classList.toggle("error", Boolean(isError));
}

// PASSWORD VISIBILITY TOGGLE
document.querySelectorAll(".auth-toggle-pw").forEach((toggleBtn) => {
    toggleBtn.addEventListener("click", () => {
        const targetId = toggleBtn.dataset.target;
        const input = targetId ? document.getElementById(targetId) : null;
        if (!input) return;

        const isPassword = input.type === "password";
        input.type = isPassword ? "text" : "password";
        toggleBtn.setAttribute(
            "aria-label",
            isPassword ? "Hide password" : "Show password"
        );
        toggleBtn.innerHTML = isPassword
            ? '<i data-lucide="eye-off"></i>'
            : '<i data-lucide="eye"></i>';
        initAuthIcons();
    });
});

// STUDENT REGISTRATION
const registerForm = document.getElementById("registerForm");
if (registerForm) {
    registerForm.addEventListener("submit", async function (event) {
        event.preventDefault();

        const fullName = document.getElementById("fullName").value.trim();
        const email = document.getElementById("email").value.trim();
        const password = document.getElementById("password").value;
        const button = document.getElementById("registerButton");

        if (password.length < 8) {
            setAuthStatus("Password must contain at least 8 characters.", true);
            return;
        }

        button.disabled = true;
        setAuthStatus("Creating your account...", false);

        try {
            const response = await fetch("/register", {
                method: "POST",
                headers: { "Content-Type": "application/json" },
                body: JSON.stringify({
                    full_name: fullName,
                    email: email,
                    password: password,
                }),
            });
            const data = await response.json();
            if (!response.ok) {
                throw new Error(data.error || "Registration failed.");
            }
            setAuthStatus(data.message, false);
            if (data.redirect) {
                window.location.href = data.redirect;
            }
        } catch (error) {
            setAuthStatus(error.message, true);
        } finally {
            button.disabled = false;
        }
    });
}

// STUDENT LOGIN
const loginForm = document.getElementById("loginForm");
if (loginForm) {
    loginForm.addEventListener("submit", async function (event) {
        event.preventDefault();

        const email = document.getElementById("email").value.trim();
        const password = document.getElementById("password").value;
        const button = document.getElementById("loginButton");

        button.disabled = true;
        setAuthStatus("Signing in...", false);

        try {
            const response = await fetch("/login", {
                method: "POST",
                headers: { "Content-Type": "application/json" },
                body: JSON.stringify({
                    email: email,
                    password: password,
                }),
            });
            const data = await response.json();
            if (!response.ok) {
                throw new Error(data.error || "Login failed.");
            }
            window.location.href = data.redirect || "/";
        } catch (error) {
            setAuthStatus(error.message, true);
        } finally {
            button.disabled = false;
        }
    });
}

document.addEventListener("DOMContentLoaded", initAuthIcons);
