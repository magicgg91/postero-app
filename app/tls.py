"""Contexte TLS partagé par tous les clients HTTP sortants.

httpx relit le magasin de certificats à chaque `httpx.Client(verify=tls.CONTEXT, )` : 31,6 ms de calcul par client sur le banc de
performance (27 décembre 2026). Postero en crée un pour chaque appel à Radarr, Sonarr, Emby, aux clients de
téléchargement et pour chaque affiche relayée. Un seul contexte, créé au démarrage avec les mêmes règles que httpx
(SSL_CERT_FILE, SSL_CERT_DIR, sinon les certificats de certifi), ramène ce coût à 0,6 ms. Un SSLContext se partage entre
threads.
"""
import os
import ssl

import certifi


def _context() -> ssl.SSLContext:
    if os.environ.get("SSL_CERT_FILE"):
        return ssl.create_default_context(cafile=os.environ["SSL_CERT_FILE"])
    if os.environ.get("SSL_CERT_DIR"):
        return ssl.create_default_context(capath=os.environ["SSL_CERT_DIR"])
    return ssl.create_default_context(cafile=certifi.where())


CONTEXT = _context()
