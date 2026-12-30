"""Busca TF-IDF preservada do assistente original do Bootcamp."""

import pandas as pd
from scipy.sparse import csr_matrix
from sklearn.feature_extraction.text import TfidfVectorizer
from sklearn.metrics.pairwise import cosine_similarity

chunks_df = pd.DataFrame()
vectorizer: TfidfVectorizer | None = None
matriz_tfidf: csr_matrix | None = None


def configurar_indice(chunks: list[dict[str, object]]) -> tuple[int, int]:
    """Cria o índice TF-IDF com as mesmas colunas e parâmetros do notebook."""
    global chunks_df, matriz_tfidf, vectorizer

    if not chunks:
        raise ValueError("Não há chunks para indexar.")

    dataframe = pd.DataFrame(chunks)
    colunas_necessarias = {
        "doc_id",
        "titulo do documento",
        "nome da seção",
        "status",
        "texto da seção",
    }
    if not colunas_necessarias.issubset(dataframe.columns):
        raise ValueError("Os chunks não contêm todas as colunas necessárias à busca.")
    if dataframe["texto da seção"].isna().any():
        raise ValueError("Há chunks sem texto para indexação.")

    novo_vectorizer = TfidfVectorizer(lowercase=True)
    nova_matriz = novo_vectorizer.fit_transform(dataframe["texto da seção"])

    chunks_df = dataframe
    vectorizer = novo_vectorizer
    matriz_tfidf = nova_matriz
    return len(chunks_df), nova_matriz.shape[1]


def buscar(pergunta, k=3, apenas_vigentes=True):
    """Retorna os k chunks mais similares, filtrando vigentes por padrão."""
    if k <= 0:
        return pd.DataFrame(columns=["doc_id", "seção", "status", "score"])

    indices_busca = chunks_df.index[chunks_df["status"].eq("vigente")] if apenas_vigentes else chunks_df.index
    matriz_vigente = matriz_tfidf.loc[indices_busca] if hasattr(matriz_tfidf, "loc") else matriz_tfidf[indices_busca]
    vetor_pergunta = vectorizer.transform([pergunta])
    scores = cosine_similarity(vetor_pergunta, matriz_vigente).ravel()

    resultados = chunks_df.loc[indices_busca].copy()
    resultados["score"] = scores
    resultados = resultados.sort_values(
        by="score", ascending=False, kind="mergesort"
    ).head(k)
    resultados = resultados.rename(columns={"nome da seção": "seção"})
    return resultados[
        ["doc_id", "seção", "status", "score", "titulo do documento", "texto da seção"]
    ].reset_index(drop=True)
