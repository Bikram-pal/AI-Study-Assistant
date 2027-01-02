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

function csrfHeaders() {
    const token = document.querySelector('meta[name="csrf-token"]')?.content;
    const headers = { "Content-Type": "application/json" };
    if (token) headers["X-CSRF-Token"] = token;
    return headers;
}

async function postAuthJson(url, payload) {
    const response = await fetch(url, {
        method: "POST",
        headers: csrfHeaders(),
        body: JSON.stringify(payload),
    });
    let data;
    try {
        data = await response.json();
    } catch (_) {
        throw new Error("The server returned an unexpected response.");
    }
    if (!response.ok) {
        const error = new Error(data.error || "The request could not be completed.");
        error.redirect = data.redirect;
        throw error;
    }
    return data;
}

async function withAuthLoading(button, loadingText, action) {
    if (!button) return;
    const originalText = button.textContent;
    button.disabled = true;
    button.classList.add("is-loading");
    button.setAttribute("aria-busy", "true");
    button.textContent = loadingText;
    try {
        return await action();
    } finally {
        button.disabled = false;
        button.classList.remove("is-loading");
        button.removeAttribute("aria-busy");
        button.textContent = originalText;
    }
}

function handleAuthError(error) {
    if (error.redirect) {
        window.location.href = error.redirect;
        return;
    }
    setAuthStatus(error.message, true);
}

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

const registerForm = document.getElementById("registerForm");
if (registerForm) {
    registerForm.addEventListener("submit", async (event) => {
        event.preventDefault();
        const button = document.getElementById("registerButton");
        setAuthStatus("Creating your account...", false);
        try {
            const data = await withAuthLoading(button, "Sending code...", () =>
                postAuthJson("/register", {
                    full_name: document.getElementById("fullName").value.trim(),
                    email: document.getElementById("email").value.trim(),
                    password: document.getElementById("password").value,
                })
            );
            setAuthStatus(data.message, false);
            if (data.redirect) window.location.href = data.redirect;
        } catch (error) {
            handleAuthError(error);
        }
    });
}

const loginForm = document.getElementById("loginForm");
if (loginForm) {
    loginForm.addEventListener("submit", async (event) => {
        event.preventDefault();
        const button = document.getElementById("loginButton");
        setAuthStatus("Signing in...", false);
        try {
            const data = await withAuthLoading(button, "Signing in...", () =>
                postAuthJson("/login", {
                    email: document.getElementById("email").value.trim(),
                    password: document.getElementById("password").value,
                })
            );
            window.location.href = data.redirect || "/";
        } catch (error) {
            handleAuthError(error);
        }
    });
}

const verifyOtpForm = document.getElementById("verifyOtpForm");
if (verifyOtpForm) {
    verifyOtpForm.addEventListener("submit", async (event) => {
        event.preventDefault();
        const button = document.getElementById("verifyOtpButton");
        setAuthStatus("Verifying your code...", false);
        try {
            const data = await withAuthLoading(button, "Verifying...", () =>
                postAuthJson("/verify-otp", {
                    email: document.getElementById("verifyEmail").value.trim(),
                    otp: document.getElementById("verificationCode").value.trim(),
                })
            );
            setAuthStatus(data.message, false);
            if (data.redirect) window.location.href = data.redirect;
        } catch (error) {
            handleAuthError(error);
        }
    });
}

const resendVerificationButton = document.getElementById("resendVerificationButton");
if (resendVerificationButton) {
    resendVerificationButton.addEventListener("click", async () => {
        setAuthStatus("Requesting a new code...", false);
        try {
            const data = await withAuthLoading(resendVerificationButton, "Sending...", () =>
                postAuthJson("/resend-otp", {
                    email: document.getElementById("verifyEmail").value.trim(),
                    purpose: "verification",
                })
            );
            setAuthStatus(data.message, false);
        } catch (error) {
            handleAuthError(error);
        }
    });
}

const forgotForm = document.getElementById("forgotPasswordForm");
if (forgotForm) {
    forgotForm.addEventListener("submit", async (event) => {
        event.preventDefault();
        const email = document.getElementById("forgotEmail").value.trim();
        const button = document.getElementById("forgotPasswordButton");
        setAuthStatus("Requesting a reset code...", false);
        try {
            const data = await withAuthLoading(button, "Sending...", () =>
                postAuthJson("/forgot-password", { email })
            );
            document.getElementById("resetOtpEmail").value = email;
            document.getElementById("forgotOtpPanel").hidden = false;
            setAuthStatus(data.message, false);
        } catch (error) {
            handleAuthError(error);
        }
    });
}

const resetOtpForm = document.getElementById("resetOtpForm");
if (resetOtpForm) {
    resetOtpForm.addEventListener("submit", async (event) => {
        event.preventDefault();
        const button = document.getElementById("verifyResetOtpButton");
        setAuthStatus("Verifying your code...", false);
        try {
            const data = await withAuthLoading(button, "Verifying...", () =>
                postAuthJson("/verify-reset-otp", {
                    email: document.getElementById("resetOtpEmail").value.trim(),
                    otp: document.getElementById("resetOtpCode").value.trim(),
                })
            );
            if (data.redirect) window.location.href = data.redirect;
        } catch (error) {
            handleAuthError(error);
        }
    });
}

const resendResetButton = document.getElementById("resendResetButton");
if (resendResetButton) {
    resendResetButton.addEventListener("click", async () => {
        setAuthStatus("Requesting a new code...", false);
        try {
            const data = await withAuthLoading(resendResetButton, "Sending...", () =>
                postAuthJson("/resend-otp", {
                    email: document.getElementById("resetOtpEmail").value.trim(),
                    purpose: "password_reset",
                })
            );
            setAuthStatus(data.message, false);
        } catch (error) {
            handleAuthError(error);
        }
    });
}

const resetPasswordForm = document.getElementById("resetPasswordForm");
if (resetPasswordForm) {
    resetPasswordForm.addEventListener("submit", async (event) => {
        event.preventDefault();
        const password = document.getElementById("newPassword").value;
        const confirmPassword = document.getElementById("confirmPassword").value;
        if (password.length < 8) {
            setAuthStatus("Password must contain at least 8 characters.", true);
            return;
        }
        if (password !== confirmPassword) {
            setAuthStatus("Passwords do not match.", true);
            return;
        }
        const button = document.getElementById("resetPasswordButton");
        setAuthStatus("Updating your password...", false);
        try {
            const data = await withAuthLoading(button, "Updating...", () =>
                postAuthJson("/reset-password", {
                    password,
                    confirm_password: confirmPassword,
                })
            );
            setAuthStatus(data.message, false);
            if (data.redirect) window.location.href = data.redirect;
        } catch (error) {
            handleAuthError(error);
        }
    });
}

document.addEventListener("DOMContentLoaded", initAuthIcons);
