/**
 * Deterministic rank layout for the relationship canvas.
 *
 * A referenced entity is placed before the entity that holds the foreign key.
 * Self-loops do not create a rank edge. Entities in a cycle share one rank.
 * Ties inside a rank follow the backend `entity_order`.
 */

export type RankedDefinition = {
  role: string;
  source_entity: string;
  target_entity: string;
  cardinality: string;
  fk_entity: string | null;
  referenced_entity: string | null;
  junction_entity: string | null;
};

export type RelationshipLayoutInput = {
  entities: readonly string[];
  definitions: readonly RankedDefinition[];
  entityOrder: readonly string[];
};

export type RelationshipLayoutNode = {
  entity: string;
  rank: number;
  index: number;
  x: number;
  y: number;
};

const ORIGIN_X = 48;
const ORIGIN_Y = 48;
const RANK_WIDTH = 280;
const ROW_HEIGHT = 140;

export function layoutRelationships(input: RelationshipLayoutInput): RelationshipLayoutNode[] {
  const entities = unique(input.entities);
  const present = new Set(entities);
  const order = new Map<string, number>();
  input.entityOrder.forEach((key, index) => {
    if (!order.has(key)) order.set(key, index);
  });

  const successors = new Map<string, string[]>();
  for (const entity of entities) successors.set(entity, []);

  const addEdge = (before: string, after: string) => {
    if (!before || !after || before === after) return;
    if (!present.has(before) || !present.has(after)) return;
    const next = successors.get(before);
    if (!next || next.includes(after)) return;
    next.push(after);
  };

  for (const definition of input.definitions) {
    if (definition.role === "many_to_many" && definition.junction_entity) {
      addEdge(definition.source_entity, definition.junction_entity);
      addEdge(definition.target_entity, definition.junction_entity);
      continue;
    }
    if (definition.referenced_entity && definition.fk_entity) {
      addEdge(definition.referenced_entity, definition.fk_entity);
      continue;
    }
    if (definition.cardinality === "one_to_many") {
      addEdge(definition.source_entity, definition.target_entity);
    } else if (definition.cardinality === "many_to_one" || definition.cardinality === "one_to_one") {
      addEdge(definition.target_entity, definition.source_entity);
    }
  }

  const compare = (left: string, right: string) => compareEntities(left, right, order);
  const visitOrder = [...entities].sort(compare);
  for (const next of successors.values()) next.sort(compare);

  const components = stronglyConnected(visitOrder, successors);
  const componentOf = new Map<string, number>();
  components.forEach((members, index) => {
    for (const member of members) componentOf.set(member, index);
  });

  const outgoing: number[][] = components.map(() => []);
  const indegree = components.map(() => 0);
  for (const [before, afters] of successors) {
    const from = componentOf.get(before);
    if (from === undefined) continue;
    for (const after of afters) {
      const to = componentOf.get(after);
      if (to === undefined || to === from || outgoing[from].includes(to)) continue;
      outgoing[from].push(to);
      indegree[to] += 1;
    }
  }

  const rank = components.map(() => 0);
  const pending = [...indegree];
  const queue: number[] = [];
  pending.forEach((degree, index) => {
    if (degree === 0) queue.push(index);
  });
  let head = 0;
  while (head < queue.length) {
    const current = queue[head];
    head += 1;
    for (const next of outgoing[current]) {
      rank[next] = Math.max(rank[next], rank[current] + 1);
      pending[next] -= 1;
      if (pending[next] === 0) queue.push(next);
    }
  }

  const grouped = new Map<number, string[]>();
  for (const entity of entities) {
    const component = componentOf.get(entity) ?? 0;
    const entityRank = rank[component] ?? 0;
    const bucket = grouped.get(entityRank);
    if (bucket) bucket.push(entity);
    else grouped.set(entityRank, [entity]);
  }

  const nodes: RelationshipLayoutNode[] = [];
  for (const entityRank of [...grouped.keys()].sort((left, right) => left - right)) {
    const bucket = grouped.get(entityRank) ?? [];
    bucket.sort(compare);
    bucket.forEach((entity, index) => {
      nodes.push({
        entity,
        rank: entityRank,
        index,
        x: ORIGIN_X + entityRank * RANK_WIDTH,
        y: ORIGIN_Y + index * ROW_HEIGHT,
      });
    });
  }
  return nodes;
}

function unique(values: readonly string[]): string[] {
  const seen = new Set<string>();
  const result: string[] = [];
  for (const value of values) {
    if (!value || seen.has(value)) continue;
    seen.add(value);
    result.push(value);
  }
  return result;
}

function compareEntities(left: string, right: string, order: Map<string, number>): number {
  const leftIndex = order.has(left) ? (order.get(left) as number) : Number.MAX_SAFE_INTEGER;
  const rightIndex = order.has(right) ? (order.get(right) as number) : Number.MAX_SAFE_INTEGER;
  if (leftIndex !== rightIndex) return leftIndex - rightIndex;
  if (left < right) return -1;
  if (left > right) return 1;
  return 0;
}

function stronglyConnected(nodes: readonly string[], successors: Map<string, string[]>): string[][] {
  const seen = new Set<string>();
  const finishing: string[] = [];
  const visit = (node: string) => {
    if (seen.has(node)) return;
    seen.add(node);
    for (const next of successors.get(node) ?? []) visit(next);
    finishing.push(node);
  };
  for (const node of nodes) visit(node);

  const predecessors = new Map<string, string[]>();
  for (const node of nodes) predecessors.set(node, []);
  for (const [before, afters] of successors) {
    for (const after of afters) predecessors.get(after)?.push(before);
  }

  const assigned = new Set<string>();
  const components: string[][] = [];
  const collect = (node: string, bucket: string[]) => {
    if (assigned.has(node)) return;
    assigned.add(node);
    bucket.push(node);
    for (const next of predecessors.get(node) ?? []) collect(next, bucket);
  };
  for (let index = finishing.length - 1; index >= 0; index -= 1) {
    const node = finishing[index];
    if (!node || assigned.has(node)) continue;
    const bucket: string[] = [];
    collect(node, bucket);
    components.push(bucket);
  }
  return components;
}
