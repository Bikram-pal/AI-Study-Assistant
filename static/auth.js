
// ==========================================
// AI STUDY ASSISTANT AUTHENTICATION
// Flask handles authentication securely
// ==========================================

// STUDENT REGISTRATION

const registerForm = document.getElementById("registerForm");

if (registerForm) {

    registerForm.addEventListener("submit", async function(event) {

        event.preventDefault();

        const fullName = document.getElementById("fullName").value.trim();
        const email = document.getElementById("email").value.trim();
        const password = document.getElementById("password").value;

        const status = document.getElementById("authStatus");
        const button = document.getElementById("registerButton");

        button.disabled = true;
        status.textContent = "Creating your account...";

        try {

            const response = await fetch("/register", {
                method: "POST",
                headers: {
                    "Content-Type": "application/json"
                },
                body: JSON.stringify({
                    full_name: fullName,
                    email: email,
                    password: password
                })
            });

            const data = await response.json();

            if (!response.ok) {
                throw new Error(data.error || "Registration failed.");
            }

            status.textContent = data.message;

            if (data.redirect) {
                window.location.href = data.redirect;
            }

        } catch (error) {

            status.textContent = error.message;

        } finally {

            button.disabled = false;

        }

    });

}


// STUDENT LOGIN

const loginForm = document.getElementById("loginForm");

if (loginForm) {

    loginForm.addEventListener("submit", async function(event) {

        event.preventDefault();

        const email = document.getElementById("email").value.trim();
        const password = document.getElementById("password").value;

        const status = document.getElementById("authStatus");
        const button = document.getElementById("loginButton");

        button.disabled = true;
        status.textContent = "Logging in...";

        try {

            const response = await fetch("/login", {
                method: "POST",
                headers: {
                    "Content-Type": "application/json"
                },
                body: JSON.stringify({
                    email: email,
                    password: password
                })
            });

            const data = await response.json();

            if (!response.ok) {
                throw new Error(data.error || "Login failed.");
            }

            window.location.href = data.redirect || "/dashboard";

        } catch (error) {

            status.textContent = error.message;

        } finally {

            button.disabled = false;

        }

    });

}
