"""Hook PreToolUse de las reglas críticas de dev-flow.

- Nadie hace force-push.
- Los agentes de dev-flow no hacen commit, push, cambios de rama/historia ni escriben con gh.
- Una rama seguida por dev-flow sólo se sube si el árbol de HEAD pasó la verificación.
- `developer` no edita tests que ya existen.

No es una frontera de seguridad (un script o alias lo esquiva): la protección de `main`
la da el ruleset del repo.
"""

import json
import os
import re
import shlex
import subprocess
import sys
from pathlib import Path

AGENTES = {"tester", "developer", "code-reviewer", "pr-reviewer", "ci-engineer", "docs-writer"}
GIT_PROHIBIDO = {
    "commit", "push", "merge", "rebase", "reset", "stash", "checkout", "switch",
    "cherry-pick", "revert",
}
GH_LECTURA = {"view", "list", "diff", "checks", "status", "watch"}
GH_API_ESCRITURA = re.compile(r"^(-f|-F|--field|--raw-field|--input)($|=)|^-[fF].")
SEPARADORES = "();<>&|\n"
TEST_PROTEGIDO = re.compile(r"(^|/)(crates/[^/]+/(tests|benches)|godot/tests)/")


def denegar(motivo):
    salida = {
        "hookSpecificOutput": {
            "hookEventName": "PreToolUse",
            "permissionDecision": "deny",
            "permissionDecisionReason": motivo,
        }
    }
    print(json.dumps(salida))
    sys.exit(0)


def segmentos(comando):
    """Parte un comando en subcomandos (listas de palabras), respetando comillas."""
    try:
        lexer = shlex.shlex(comando, posix=True, punctuation_chars=SEPARADORES)
        lexer.whitespace = " \t\r"
        lexer.whitespace_split = True
        lexer.commenters = ""
        tokens = list(lexer)
    except ValueError:  # comillas sin cerrar (here-strings, heredocs)
        tokens = re.sub(r"([();<>&|\n`])", r" ; ", comando).split()
    actual = []
    for token in tokens:
        if token and all(c in SEPARADORES for c in token):
            if actual:
                yield actual
            actual = []
        else:
            actual.append(token)
    if actual:
        yield actual


def invocaciones(comando, cwd, nivel=0):
    """Devuelve (programa, argumentos, cwd) de cada `git` o `gh` del comando."""
    for palabras in segmentos(comando):
        while palabras and (
            re.match(r"^\w+=", palabras[0])
            or palabras[0] in {"command", "time", "env", "nohup", "timeout", "$"}
            or palabras[0].isdigit()
        ):
            palabras = palabras[1:]
        if not palabras:
            continue
        programa = re.split(r"[\\/]", palabras[0])[-1].lower().removesuffix(".exe")
        resto = palabras[1:]
        if programa in {"cd", "set-location"} and resto:
            cwd = os.path.join(cwd, resto[-1])
        elif programa in {"bash", "sh", "powershell", "pwsh"} and nivel < 2:
            for i, palabra in enumerate(resto[:-1]):
                if palabra.lower() in {"-c", "-lc", "-command"}:
                    yield from invocaciones(resto[i + 1], cwd, nivel + 1)
        elif programa in {"git", "gh"}:
            yield programa, resto, cwd


def subcomando_git(args, cwd):
    """Salta las opciones globales de git y devuelve (subcomando, resto, cwd)."""
    i = 0
    while i < len(args) and args[i].startswith("-"):
        if args[i] == "-C" and i + 1 < len(args):
            cwd = os.path.join(cwd, args[i + 1])
        i += 2 if args[i] in {"-C", "-c", "--git-dir", "--work-tree"} else 1
    if i >= len(args):
        return "", [], cwd
    return args[i], args[i + 1:], cwd


def gh_escribe(args):
    palabras = [a for a in args if not a.startswith("-")]
    if not palabras:
        return False
    if palabras[0] == "api":
        for i, arg in enumerate(args):
            if GH_API_ESCRITURA.match(arg):
                return True
            metodo = None
            if arg in {"-X", "--method"} and i + 1 < len(args):
                metodo = args[i + 1]
            elif arg.startswith("--method="):
                metodo = arg.split("=", 1)[1]
            elif arg.startswith("-X") and len(arg) > 2:
                metodo = arg[2:]
            if metodo and metodo.upper() != "GET":
                return True
        return False
    return len(palabras) > 1 and palabras[1] not in GH_LECTURA


def git(cwd, *args):
    r = subprocess.run(["git", "-C", cwd, *args], capture_output=True, text=True)
    return r.stdout.strip() if r.returncode == 0 else ""


def verificar_push(cwd):
    raiz = git(cwd, "rev-parse", "--show-toplevel")
    rama = git(cwd, "branch", "--show-current")
    if not raiz or not rama:
        return
    seguidas = []
    for estado in Path(raiz, ".dev-flow").glob("*/estado.md"):
        texto = estado.read_text(encoding="utf-8", errors="replace")
        if re.search(rf"^[-* ]*rama:\s*`?{re.escape(rama)}`?\s*$", texto, re.M | re.I):
            seguidas.append(estado.parent)
    if not seguidas:
        return
    arbol = git(cwd, "rev-parse", "HEAD^{tree}")
    for carpeta in seguidas:
        sello = carpeta / "verificado"
        if sello.is_file() and sello.read_text(encoding="utf-8").strip() == arbol:
            return
    denegar(
        f"La rama {rama} la sigue dev-flow y el árbol de HEAD no pasó la verificación. "
        "Corré `bash .claude/skills/dev-flow/verificar.sh todo .dev-flow/<tarea>`, commiteá "
        "eso mismo y hacé el push en un comando aparte."
    )


def revisar_comando(comando, cwd, agente):
    for programa, args, donde in invocaciones(comando, cwd):
        if programa == "gh":
            if agente in AGENTES and gh_escribe(args):
                denegar(f"El agente {agente} no escribe en GitHub: eso lo hace el orquestador.")
            continue
        sub, resto, donde = subcomando_git(args, donde)
        if sub == "push" and any(
            a.startswith("--force") or re.match(r"^-[a-zA-Z]*f", a) or a.startswith("+")
            for a in resto
        ):
            denegar("Force-push prohibido en este repo.")
        if agente in AGENTES and sub in GIT_PROHIBIDO:
            denegar(f"El agente {agente} no puede usar `git {sub}`: eso lo hace el orquestador.")
        if sub == "push":
            verificar_push(donde)


def main():
    datos = json.loads(sys.stdin.buffer.read().decode("utf-8"))
    herramienta = datos.get("tool_name", "")
    entrada = datos.get("tool_input") or {}
    agente = datos.get("agent_type")
    cwd = datos.get("cwd") or os.getcwd()

    if herramienta in {"Bash", "PowerShell"}:
        revisar_comando(entrada.get("command", ""), cwd, agente)
    elif herramienta in {"Edit", "Write"} and agente == "developer":
        ruta = os.path.join(cwd, entrada.get("file_path", ""))
        if TEST_PROTEGIDO.search(ruta.replace("\\", "/")) and os.path.exists(ruta):
            denegar(
                "`developer` no modifica tests existentes. Si el test está mal, "
                "respondé BLOQUEADO y explicá por qué."
            )


if __name__ == "__main__":
    main()
