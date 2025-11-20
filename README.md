# Classificador

App simples para classificar textos em categorias booleanas.

## Rodando

1. Instale as dependências:

```bash
pip install -r requirements.txt
```

2. Inicie o app:

```bash
streamlit run app.py
```

A aplicação abrirá no navegador. Faça login com um usuário definido em `config.yaml` (ex.: `fulano`/`pass123`). As classificações de cada usuários são armazenadas no `database.db`, tabela `annotations`, com colunas para cada categoria definida em `config.yaml`.
