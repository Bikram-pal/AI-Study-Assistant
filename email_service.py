import os
import smtplib
import ssl
from email.message import EmailMessage

from flask import render_template


def send_otp_email(recipient, full_name, otp, purpose):
    settings = {
        "server": os.getenv("MAIL_SERVER"),
        "port": os.getenv("MAIL_PORT"),
        "username": os.getenv("MAIL_USERNAME"),
        "password": os.getenv("MAIL_PASSWORD"),
    }
    if not all(settings.values()):
        raise RuntimeError("Email delivery is not configured.")

    try:
        port = int(settings["port"])
    except ValueError as error:
        raise RuntimeError("Email delivery is not configured.") from error

    if purpose == "verification":
        subject = "Verify your Study AI email"
        template = "emails/verification_otp.html"
        text = (
            f"Hello {full_name},\n\n"
            f"Your Study AI verification code is {otp}.\n"
            "It expires in 5 minutes. If you did not request this, ignore this email."
        )
    elif purpose == "password_reset":
        subject = "Reset your Study AI password"
        template = "emails/password_reset_otp.html"
        text = (
            f"Hello {full_name},\n\n"
            f"Your Study AI password reset code is {otp}.\n"
            "It expires in 5 minutes. If you did not request this, secure your account."
        )
    else:
        raise ValueError("Unsupported OTP email purpose.")

    message = EmailMessage()
    message["Subject"] = subject
    message["From"] = settings["username"]
    message["To"] = recipient
    message.set_content(text)
    message.add_alternative(
        render_template(
            template,
            full_name=full_name,
            otp=otp,
        ),
        subtype="html",
    )

    with smtplib.SMTP(settings["server"], port, timeout=15) as smtp:
        smtp.ehlo()
        smtp.starttls(context=ssl.create_default_context())
        smtp.ehlo()
        smtp.login(settings["username"], settings["password"])
        rejected = smtp.send_message(message)
        if rejected:
            raise RuntimeError("Email delivery was rejected.")
