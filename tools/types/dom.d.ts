// Types pour la vérification de app/static/*.js (tsc -p jsconfig.json) : rien n'est compilé ni livré.
// L'interface ne cherche que ses propres éléments (champs, boutons, images…) : querySelector et querySelectorAll
// les rendent sans type précis, et la cible d'un événement est toujours un élément de la page.
interface ParentNode {
  querySelector<E extends Element = any>(selectors: string): E | null;
  querySelectorAll<E extends Element = any>(selectors: string): NodeListOf<E>;
}
interface Element {
  closest<E extends Element = any>(selectors: string): E | null;
}
interface EventTarget {
  closest<E extends Element = any>(selectors: string): E | null;
}
