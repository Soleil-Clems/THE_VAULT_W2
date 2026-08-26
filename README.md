# The Vault

Un coffre relationnel normalisé pour le pipeline El Dorado. Transforme le `refinery.db` plat et dénormalisé de la Semaine 1 en un vrai schéma — auteurs, livres, sujets, reviews — avec clés étrangères, contraintes, index et vues.

S'appuie directement sur **El Dorado** (Semaine 1) : réutilise `data/silver/clean.json` tel quel. Pas de nouvel extract, pas de nouveau transform.

## Installation

```bash
uv sync
```

Place les données nettoyées dans `data/silver/clean.json` (produit par le pipeline El Dorado). Les chemins sont configurés dans `config.yaml` :

```yaml
schema_path: "schema.sql"
db_path: "data/refinery.db"
clean_json_path: "data/silver/clean.json"
```

## Usage

```bash
uv run vault.py build                                    # crée le schéma + charge les données (idempotent)
uv run vault.py query --view v_prolific_authors
uv run vault.py query --view v_book_full
uv run vault.py query --view v_subject_popularity
uv run vault.py explain --sql "SELECT * FROM reviews WHERE book_id = 11"
uv run vault.py stats
```

## Schéma

| Table | Rôle | Colonnes clés |
|---|---|---|
| `authors` | Un auteur = une ligne | `author_id` (PK), `name` (UNIQUE), `birth_year`, `death_year` |
| `books` | Un livre = une ligne | `book_id` (PK), `title`, `author_id` (FK), `language`, `download_count` |
| `subjects` | Un sujet = une ligne unique | `subject_id` (PK), `subject_name` (UNIQUE) |
| `book_subjects` | Table de jonction, many-to-many livre ↔ sujet | `book_id` (FK), `subject_id` (FK), PK composite |
| `reviews` | Une review = une ligne ; un livre peut en avoir 0, 1 ou plusieurs | `review_id` (PK), `book_id` (FK), `rating` (CHECK 1-5), `date_added`, `reviewer`, `recommend` |

Le DDL complet vit dans [`schema.sql`](schema.sql), séparé du code Python pour rester lisible, revoyable, et rejouable indépendamment.

**Contraintes appliquées :**
- `PRAGMA foreign_keys = ON` — SQLite n'impose pas les FK par défaut, ça comble ce trou.
- `FOREIGN KEY` sur `books.author_id`, `book_subjects.book_id`/`subject_id`, `reviews.book_id`.
- `UNIQUE` sur `authors.name` et `subjects.subject_name` — nécessaire pour la logique "get or create" dans `build()`, pour éviter les auteurs/sujets dupliqués entre plusieurs livres.
- `CHECK (rating BETWEEN 1 AND 5)` sur `reviews.rating`.

### Pourquoi ce schéma (1NF / 2NF / 3NF)

La table plate de la Semaine 1 violait la normalisation de trois façons concrètes :

1. **1NF (groupe répétitif) :** `subjects` était une liste aplatie dans une seule colonne JSON. `WHERE subject = 'Fantasy fiction'` était impossible sans parser du texte d'abord.
   → Corrigé en séparant `subjects` + la table de jonction `book_subjects`.
2. **3NF (dépendance transitive) :** les champs auteur (`author`, `author_birth_year`, `author_death_year`) étaient dupliqués sur chaque ligne de livre, alors qu'ils ne dépendent que de l'auteur, pas du livre.
   → Corrigé en extrayant `authors` comme table à part.
3. **Mélange de deux entités :** la table plate supposait au maximum une review par livre, alors qu'un livre peut en avoir zéro, une, ou plusieurs.
   → Corrigé en donnant à `reviews` sa propre table, avec `book_id` en clé étrangère plutôt qu'en colonnes inline.

Une table de jonction (`book_subjects`) est la bonne réponse pour le many-to-many livre↔sujet — pas une colonne JSON (viole la 1NF, non requêtable), et pas des colonnes fixes type `subject1`/`subject2` (plafonne le nombre de sujets possibles, et reste non requêtable par sujet).

## Index

```sql
CREATE INDEX IF NOT EXISTS idx_books_author_id ON books(author_id);
CREATE INDEX IF NOT EXISTS idx_reviews_book_id ON reviews(book_id);
```

Les deux portent sur des colonnes de clé étrangère utilisées dans chaque `JOIN` de `v_book_full` et `v_prolific_authors`.

**Preuve que les index sont réellement utilisés** — `EXPLAIN QUERY PLAN` avant/après, mêmes requêtes :

| Requête | Avant l'index | Après l'index |
|---|---|---|
| `SELECT * FROM reviews WHERE book_id = 11` | `SCAN reviews` | `SEARCH reviews USING INDEX idx_reviews_book_id (book_id=?)` |
| `SELECT * FROM books WHERE author_id = 12` | `SCAN books` | `SEARCH books USING INDEX idx_books_author_id (author_id=?)` |

Sans index, SQLite lit chaque ligne de la table pour trouver les correspondances (`SCAN`). Avec, SQLite saute directement aux lignes concernées (`SEARCH ... USING INDEX`) au lieu de tout parcourir — le coût ne croît plus linéairement avec la taille de la table.

Note : une `PRIMARY KEY` crée déjà automatiquement son propre index (vérifié via les entrées `sqlite_autoindex_*`), donc aucun index supplémentaire n'était nécessaire sur `book_id`/`author_id`/`subject_id` *en tant que clés primaires* — seulement sur les colonnes de clé étrangère qui n'en avaient pas déjà un.

## Vues

Les trois sont des requêtes vivantes (`CREATE VIEW`), recalculées à chaque appel — pas un instantané des données au moment de la création.

- **`v_prolific_authors`** — auteurs triés par nombre de livres (`LEFT JOIN` + `GROUP BY`, donc les auteurs avec 0 livre apparaissent quand même, avec `total_books = 0`).
- **`v_book_full`** — chaque livre avec son auteur, ses sujets agrégés via `GROUP_CONCAT`, et sa note moyenne sur l'ensemble de ses reviews.
- **`v_subject_popularity`** — sujets triés par nombre de livres associés, avec la note moyenne des livres taggés de ce sujet.

## Stats

`vault.py stats` lit les comptes de lignes **directement depuis `refinery.db`** à chaque appel — sans dépendre d'un état en mémoire issu d'un `build()` précédent. Ça corrige le réflexe identifié mais pas corrigé lors de El Dorado (Semaine 1), où `stats` ne fonctionnait que juste après un `build` dans le même process. Ici, lancer `uv run vault.py stats` seul, dans un process neuf, sans commande préalable dans la même session, donne quand même les bons comptes.

## Idempotence

`build()` est sûr à relancer :
- `CREATE TABLE/VIEW/INDEX IF NOT EXISTS` — la création du schéma ne plante jamais au second lancement.
- Auteurs et sujets utilisent un pattern **get-or-create** (`get_or_create_id`) : recherche par la colonne `UNIQUE` d'abord, insertion seulement si rien trouvé. Sans ça, deux livres du même auteur créeraient deux lignes auteur dupliquées, puisque `author_id` est auto-généré et jamais connu à l'avance depuis `clean.json`.
- Livres et reviews utilisent `INSERT OR REPLACE` sur leur clé primaire.
- `book_subjects` utilise `INSERT OR IGNORE` sur sa clé primaire composite.

Lancer `uv run vault.py build` deux fois de suite produit les mêmes comptes de lignes les deux fois.

## Notes de conception / prépa soutenance

- **Pourquoi pas `CREATE OR REPLACE` ?** SQLite ne le supporte pas (contrairement à PostgreSQL) — seulement `IF NOT EXISTS`, qui ne fait rien si l'objet existe déjà, même si sa définition a changé dans `schema.sql`. Pour forcer une mise à jour en développement : `DROP ... IF EXISTS` avant de recréer.
- **Risque de fan-out dans `v_book_full` :** combiner `AVG(rating)` et `GROUP_CONCAT(subjects)` dans la même requête, en joignant deux relations one-to-many (`reviews`, `subjects`), peut dupliquer des lignes et fausser la moyenne si un livre a un jour plusieurs reviews en même temps que plusieurs sujets. Pas déclenché actuellement par ce jeu de données (peu de vraies reviews), mais à surveiller si les données de review grossissent.
- **`author_id NOT NULL` :** les livres sans auteur dans `clean.json` sont entièrement ignorés dans `build()`, plutôt qu'insérés avec `author_id = NULL` — un choix délibéré, cohérent avec la contrainte `NOT NULL` sur `books.author_id`.

## Structure du repo

```
.
├── vault.py
├── config.yaml
├── schema.sql
├── README.md
├── db.py
├── pyproject.toml
├── uv.lock
├── docs/
│   └── erd.png
└── data/
    ├── silver/clean.json   # réutilisé depuis El Dorado
    └── refinery.db         # gitignored
```