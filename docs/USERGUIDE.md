# User guide

> Section en cours de rédaction : seules certaines fonctionnalités sont documentées pour l'instant.

## Choix de rôles (`/roles`)

Permet de publier un message avec des **boutons** : chaque bouton donne (ou retire) un rôle au membre qui clique.

Les commandes sont réservées aux rôles administrateurs et s'utilisent dans le salon de commandes du bot.

| Commande | Description |
| --- | --- |
| `/roles create <channel>` | Ouvre un assistant (visible de vous seul) pour créer le message dans `channel`. |
| `/roles edit <message>` | Rouvre l'assistant sur un message existant (rôles, texte, mode, durée). |
| `/roles list` | Liste les messages de rôles du serveur. |
| `/roles delete <message> [delete_message]` | Désactive le message (retire les boutons) ou le supprime. |
| `/roles history [member]` | Affiche les 20 derniers changements de rôles (éventuellement d'un membre). |
| `/roles export` | Exporte tout l'historique en CSV. |
| `/roles help [show]` | Affiche l'aide. |

`<message>` accepte l'ID du message ou son lien (clic droit → *Copier le lien du message*).

### Assistant de création

1. Choisir les rôles proposés dans le premier menu.
2. Choisir le mode dans le second menu.
3. *Texte & durée* : titre, description et durée optionnelle (en jours) des rôles.
4. *Publier* (ou *Mettre à jour* en édition).

### Rôles proposables

Seuls ces rôles peuvent être proposés (`SELF_ASSIGNABLE_ROLES` dans `helpers/constants.py`) :

| Rôle | Emoji |
| --- | --- |
| agent MyFab | 🧰 |
| Pôle Numérique | 💻 |
| Pôle Event | 🎉 |
| Pôle Partenariat | 🤝 |
| Pôle Communication | 📣 |
| Pôle Formation | 🎓 |

La correspondance avec les rôles Discord ignore la casse et les accents (`Pole numerique` = `Pôle Numérique`).

> **Dérogation volontaire :** ces messages permettent de rejoindre un pôle sans passer par son Respo (qui reste
> nécessaire pour `/user add_role`). Le rôle `Pôle Numérique` ne donne donc plus accès à `/log export`, réservé au
> `Respo Numérique`.

### Fonctionnement pour les membres

- Il faut avoir le rôle **Membre ✓** pour pouvoir cliquer.
- Cliquer sur un bouton donne le rôle ; recliquer le retire. La réponse n'est visible que par le membre.
- Mode `normal` : plusieurs rôles possibles. Mode `unique` : choisir un rôle retire les autres rôles du message.
- Si une durée est configurée, le rôle est retiré automatiquement à l'échéance (vérification toutes les 5 minutes,
  y compris pour les échéances passées pendant que le bot était éteint).

### Journalisation

Chaque changement (ajout, retrait, remplacement en mode unique, expiration) est :

- envoyé dans le salon de logs configuré avec `/log set` (sans notifier les personnes mentionnées) ;
- conservé dans l'historique (`/roles history`, `/roles export`), 365 jours / 5000 entrées maximum par serveur.

### Robustesse

- Les boutons restent fonctionnels après un redémarrage du bot.
- Au démarrage, les messages supprimés pendant que le bot était éteint sont oubliés, et les autres sont rafraîchis.
- Supprimer un message ou un rôle nettoie automatiquement les données correspondantes.

### Règles de sécurité

- Refus des rôles `@everyone`, gérés par une intégration, ou ayant une permission de modération / administration
  (administrateur, expulser, bannir, exclure, gérer serveur / rôles / salons / messages / fils / webhooks / expressions /
  événements / pseudos, voir les logs d'audit, mentionner @everyone). Vérifié à la publication **et** à chaque clic.
- Un membre ne peut cliquer qu'une fois toutes les 3 secondes (anti-spam des logs et de l'historique).
- L'export CSV neutralise les cellules commençant par `=`, `+`, `-` ou `@` (injection de formules dans Excel).
- Le rôle du bot doit être **au-dessus** des rôles proposés, et le bot doit avoir la permission *Gérer les rôles*.
- Un administrateur ne peut pas proposer un rôle supérieur ou égal à son propre rôle le plus haut.

Les données sont stockées dans `data/self_roles_state.json`.
