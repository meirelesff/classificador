"""Streamlit application for manual classification of social media posts."""
from __future__ import annotations

import html
import random
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from typing import Dict, Iterable, List, Optional, Sequence, Set, Tuple

import pandas as pd
import streamlit as st
import yaml

BASE_DIR = Path(__file__).parent
CONFIG_PATH = BASE_DIR / "config.yaml"
DEFAULT_DB = "database.db"


@st.cache_data(show_spinner=False)
def load_config(path: Path = CONFIG_PATH) -> Dict:
    """Load configuration from YAML."""
    if not path.exists():
        raise FileNotFoundError(
            "Arquivo config.yaml não encontrado. Crie o arquivo conforme a especificação."
        )
    with path.open("r", encoding="utf-8") as stream:
        config = yaml.safe_load(stream) or {}

    if "users" not in config:
        raise ValueError("Seção 'users' ausente no config.yaml.")
    if "categories" not in config or not config["categories"]:
        raise ValueError("Defina ao menos uma categoria em config.yaml.")

    return config


# Set Streamlit configuration early.
CONFIG = load_config()
st.set_page_config(
    page_title=CONFIG.get("app_title", "Classificador"),
    layout="wide",
    initial_sidebar_state="expanded",
)


@st.cache_data(show_spinner=False)
def load_assignments(csv_path: Path) -> pd.DataFrame:
    """Load assignment mapping from CSV."""
    if not csv_path.exists():
        raise FileNotFoundError("Arquivo assignments.csv não encontrado na pasta data/.")
    df = pd.read_csv(csv_path, dtype={"ct_id": str, "username": str})
    required = {"ct_id", "username"}
    missing = required - set(df.columns)
    if missing:
        raise ValueError(f"Colunas ausentes em assignments.csv: {', '.join(missing)}")
    df["ct_id"] = df["ct_id"].astype(str)
    df["username"] = df["username"].astype(str)
    return df


@st.cache_data(show_spinner=False)
def load_posts(csv_path: Path) -> pd.DataFrame:
    """Load source posts and normalize column names."""
    if not csv_path.exists():
        raise FileNotFoundError("Arquivo source_posts.csv não encontrado na pasta data/.")

    df = pd.read_csv(csv_path, dtype=str).fillna("")
    rename_map = {"texto": "text", "texto_original": "text", "Texto": "text"}
    for old, new in rename_map.items():
        if old in df.columns and "text" not in df.columns:
            df = df.rename(columns={old: new})

    if "text" not in df.columns:
        raise ValueError("A coluna 'text' (ou 'texto') é obrigatória em source_posts.csv.")
    if "ct_id" not in df.columns:
        raise ValueError("A coluna 'ct_id' é obrigatória em source_posts.csv.")
    if "source" not in df.columns:
        df["source"] = "Não informado"

    df["ct_id"] = df["ct_id"].astype(str)
    return df[["ct_id", "text", "source"]]


@st.cache_resource(show_spinner=False)
def get_connection(db_path: Path) -> sqlite3.Connection:
    conn = sqlite3.connect(db_path, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    return conn


def ensure_base_table(conn: sqlite3.Connection) -> None:
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS annotations (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            ct_id TEXT NOT NULL,
            username TEXT NOT NULL,
            timestamp TEXT NOT NULL,
            UNIQUE (ct_id, username)
        );
        """
    )
    conn.commit()


def ensure_category_columns(conn: sqlite3.Connection, categories: Sequence[Dict]) -> None:
    existing_cols = {
        row["name"] for row in conn.execute("PRAGMA table_info(annotations)").fetchall()
    }
    for category in categories:
        column = category["id"]
        if column not in existing_cols:
            conn.execute(f'ALTER TABLE annotations ADD COLUMN "{column}" INTEGER DEFAULT 0;')
    conn.commit()


def init_db(conn: sqlite3.Connection, categories: Sequence[Dict]) -> None:
    ensure_base_table(conn)
    ensure_category_columns(conn, categories)


def authenticate(username: str, password: str, credentials: Dict[str, str]) -> bool:
    if not username or not password:
        return False
    expected = credentials.get(username.strip())
    return expected is not None and expected == password


def safe_text(text: str) -> str:
    sanitized = html.escape(text or "")
    return sanitized.replace("\n", "  \n")


def inject_styles() -> None:
    st.markdown(
        """
        <style>
        .post-card {
            border: 1px solid rgba(49, 51, 63, 0.2);
            padding: 1.25rem;
            border-radius: 0.75rem;
            background: var(--background-color);
        }
        .post-card p {
            margin-bottom: 0.5rem;
        }
        .post-card .source {
            color: #6c757d;
            font-size: 0.9rem;
        }
        .post-card .body {
            white-space: pre-wrap;
            font-size: 1rem;
            line-height: 1.5;
            margin: 0.5rem 0;
        }
        .post-card .identifier {
            color: #93969b;
            font-size: 0.85rem;
        }
        </style>
        """,
        unsafe_allow_html=True,
    )


def get_assigned_ids(assignments: pd.DataFrame, username: str) -> List[str]:
    user_tasks = assignments.loc[assignments["username"] == username, "ct_id"]
    return sorted(user_tasks.astype(str).unique())


def get_completed_ids(conn: sqlite3.Connection, username: str) -> Set[str]:
    rows = conn.execute(
        "SELECT ct_id FROM annotations WHERE username = ?",
        (username,),
    ).fetchall()
    return {row["ct_id"] for row in rows}


def pick_random_post(posts: pd.DataFrame, ct_ids: Sequence[str]) -> Optional[pd.Series]:
    if not ct_ids:
        return None
    available = posts[posts["ct_id"].isin(ct_ids)]
    if available.empty:
        return None
    choice = random.choice(available.index.tolist())
    return available.loc[choice]


def save_annotation(
    conn: sqlite3.Connection,
    ct_id: str,
    username: str,
    categories: Sequence[Dict],
    responses: Dict[str, bool],
) -> None:
    timestamp = datetime.now(timezone.utc).isoformat()
    category_ids = [cat["id"] for cat in categories]
    columns = ["ct_id", "username", "timestamp", *category_ids]
    values = [
        ct_id,
        username,
        timestamp,
        *[int(bool(responses.get(cat_id, False))) for cat_id in category_ids],
    ]

    placeholders = ", ".join(["?"] * len(columns))
    update_clause = ", ".join(
        [f'{col}=excluded.{col}' for col in columns if col not in {"ct_id", "username"}]
    )

    sql = (
        f"INSERT INTO annotations ({', '.join(columns)}) VALUES ({placeholders}) "
        f"ON CONFLICT(ct_id, username) DO UPDATE SET {update_clause};"
    )
    conn.execute(sql, values)
    conn.commit()


def render_login(config: Dict) -> None:
    st.title(config.get("app_title", "Classificador"))
    st.subheader("Acesso")
    st.markdown(
        "Insira o seu usuário e senha para começar a classificar."
    )

    with st.form("login_form"):
        username = st.text_input("Usuário")
        password = st.text_input("Senha", type="password")
        submitted = st.form_submit_button("Entrar")

    if submitted:
        if authenticate(username, password, config["users"]):
            st.session_state.user = username.strip()
            st.success(f"Bem-vindo, {st.session_state.user}!")
            st.rerun()
        else:
            st.error("Credenciais inválidas. Tente novamente.")


def show_progress(completed: int, total: int) -> None:
    st.subheader("Progresso")
    if total == 0:
        st.info("Nenhum texto foi atribuído ao seu usuário.")
        return
    ratio = completed / total
    st.metric("Textos concluídos", f"{completed}/{total}")
    st.progress(ratio)


def render_post_card(post: pd.Series) -> None:
    st.markdown(f'<div class="post-card" style="font-size: 1.3em;">{safe_text(post.get("text", ""))}</div><br>', unsafe_allow_html=True)
    st.markdown(
        f"<p class='source'>Fonte: {html.escape(str(post.get('source', 'Não informado')))}</p>",
        unsafe_allow_html=True,
    )


def render_classification_form(
    categories: Sequence[Dict],
    current_post: pd.Series,
    current_user: str,
    conn: sqlite3.Connection,
) -> None:
    with st.sidebar:
        st.header("Classificar texto")
        st.caption("Selecione todas as etiquetas que se aplicam ao post exibido.")

        with st.form("classification_form", clear_on_submit=True):
            responses: Dict[str, bool] = {}
            for category in categories:
                responses[category["id"]] = st.checkbox(
                    label=category["label"],
                    help=category.get("description", ""),
                )
            submitted = st.form_submit_button("Salvar & Próximo")

        if submitted:
            save_annotation(conn, current_post["ct_id"], current_user, categories, responses)
            st.success("Anotação salva com sucesso!")
            st.rerun()

        st.write(f"Usuário: **{current_user}**")
        if st.button("Sair", type="secondary"):
            st.session_state.user = None
            st.rerun()


def main() -> None:
    config = CONFIG

    data_cfg = config.get("data", {})
    assignments_path = BASE_DIR / data_cfg.get("assignments_csv", "data/assignments.csv")
    posts_path = BASE_DIR / data_cfg.get("posts_csv", "data/source_posts.csv")
    db_path = BASE_DIR / config.get("database_path", DEFAULT_DB)

    conn = get_connection(db_path)
    init_db(conn, config["categories"])

    if "user" not in st.session_state or not st.session_state.get("user"):
        render_login(config)
        return

    current_user = st.session_state["user"]

    try:
        assignments = load_assignments(assignments_path)
        posts = load_posts(posts_path)
    except (FileNotFoundError, ValueError) as exc:
        st.error(str(exc))
        return

    assigned_ids = get_assigned_ids(assignments, current_user)
    completed_ids = get_completed_ids(conn, current_user)
    todo_ids = sorted(set(assigned_ids) - completed_ids)

    inject_styles()
    st.title(config.get("app_title", "Classificador"))
    show_progress(len(completed_ids), len(assigned_ids))

    if not assigned_ids:
        st.info("Nenhum texto foi atribuído para o seu usuário. Verifique o arquivo assignments.csv.")
        return

    if not todo_ids:
        st.success("🎉 Textos classificados! Não há novas tarefas por enquanto.")
        st.balloons()
        return

    current_post = pick_random_post(posts, todo_ids)
    if current_post is None:
        st.warning("Não encontramos o texto selecionado no arquivo source_posts.csv.")
        return

    col_post, col_buffer = st.columns([3, 1], gap="large")
    with col_post:
        render_post_card(current_post)

    render_classification_form(config["categories"], current_post, current_user, conn)


if __name__ == "__main__":
    main()
