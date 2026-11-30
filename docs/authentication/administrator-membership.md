# Administratorzuordnung

Die Gruppe **Administrators** vergibt Administratorzugriff. Beim Bearbeiten
eines Kontos bestimmt die ausdrücklich gespeicherte Gruppenliste die Zuordnung.
Wenn du die Gruppe aus der Liste entfernst, verliert das Konto den
Administratorzugriff. API-Aufrufe, die eine Rolle ohne Gruppenliste ändern,
aktualisieren die Mitgliedschaft entsprechend.

PrintOps schützt den letzten aktiven Administrator beim Ändern der Rolle,
Entfernen aus der Gruppe, Deaktivieren und Löschen. Weise einem weiteren
aktiven Konto Administratorzugriff zu, bevor du das letzte Administratorkonto
in der lokalen Benutzerverwaltung änderst.

Bei einer verwalteten LDAP-Zuordnung übernimmt PrintOps die
Administrator-Mitgliedschaft aus der LDAP-Anmeldung. Änderungen im LDAP
werden bei der nächsten erfolgreichen LDAP-Anmeldung synchronisiert.

## Administrator assignment

The **Administrators** group grants administrator access. When editing an
account, an explicitly saved group list determines its assignment. Removing
the group removes administrator access. API requests that change a role
without supplying a group list update membership accordingly.

PrintOps protects the last active administrator when changing roles, removing
memberships, deactivating accounts and deleting accounts. Assign administrator
access to another active account before changing the last administrator in
local user management.

When LDAP manages the assignment, PrintOps uses the administrator membership
from the LDAP sign-in. LDAP changes are synchronized at the next successful
LDAP sign-in.
