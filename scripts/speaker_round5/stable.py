"""Local deterministic initialization for automatic CAM++ clustering only."""


def stable_cluster(vectors, backend):
    from sklearn.cluster import HDBSCAN, k_means

    if len(vectors) < 2048:
        # Each diarization call owns its own backend instance.
        backend.spectral_cluster.cluster_embs = lambda emb, k: k_means(emb, k, random_state=0)[1]
        return backend(vectors, oracle_num=None)

    from umap.umap_ import UMAP

    config = backend.umap_hdbscan_cluster
    reduced = UMAP(
        n_neighbors=config.n_neighbors,
        min_dist=0.0,
        n_components=config.n_components,
        metric=config.metric,
        random_state=0,
        n_jobs=1,
    ).fit_transform(vectors)
    labels = HDBSCAN(
        min_samples=config.min_samples, min_cluster_size=config.min_cluster_size, allow_single_cluster=True
    ).fit_predict(reduced)
    if labels.max() < 0:
        return labels
    return backend.merge_by_cos(labels, vectors, backend.model_config["merge_thr"])
