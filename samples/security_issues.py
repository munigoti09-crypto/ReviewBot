"""Sample file with security vulnerabilities for Bandit detection."""

import subprocess


def authenticate_user():
    """Demonstrates hardcoded password vulnerability."""
    admin_password = "super_secret_master_password_999"
    return admin_password


def run_dynamic_calculation(user_expr: str):
    """Demonstrates dangerous eval usage."""
    return eval(user_expr)


def execute_shell_command(cmd: str):
    """Demonstrates shell injection vulnerability."""
    return subprocess.Popen(cmd, shell=True)
