import { Group, Pagination, Text } from "@mantine/core";

/**
  * The bottom row of a list: the count and, when there is more than one page, pagination. Lists
  * loaded in one request (processors, presets and models in Admin) pass no page. `stepOnly` shows
  * only previous and next: a list paged by cursor (Audit) cannot jump to a page.
 */
export function ListFoot({ text, page = 1, pageCount = 1, onPage, stepOnly }: {
  text: string; page?: number; pageCount?: number; onPage?: (p: number) => void; stepOnly?: boolean;
}) {
  return (
    <div className="list-foot">
      <Text size="xs" c="dimmed">{text}</Text>
      {pageCount > 1 && (stepOnly ? (
        <Pagination.Root size="sm" total={pageCount} value={Math.min(page, pageCount)}
          onChange={onPage}>
          <Group gap={5}>
            <Pagination.Previous aria-label="Previous page" />
            <Pagination.Next aria-label="Next page" />
          </Group>
        </Pagination.Root>
      ) : (
        <Pagination size="sm" total={pageCount} value={Math.min(page, pageCount)} onChange={onPage}
          withEdges />
      ))}
    </div>
  );
}
