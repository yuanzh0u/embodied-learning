"""检索 layer: query planning, source harvesters and search backends.

External sources (arXiv, Semantic Scholar, OpenReview, papercopilot, ...) are
catalogued in ``embodied_learning/sources.py`` with their pacing groups and
polling strategies; ``openreview.py`` and ``papercopilot.py`` are the two
conference-list harvesters distilled from the ICLR 2027 run, with the venue
catalog (ICLR/CVPR/ICCV/ECCV/3DV/IROS/ICRA/SIGGRAPH/SIGGRAPH Asia) in
``conferences.py`` and the journal catalog (TPAMI/IJCV/TOG/RA-L/...) in
``journals.py``; ``openalex.py`` harvests journal works with abstracts.
"""
