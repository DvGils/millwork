// The items of a menu, as `ui.MenuItem` says them: of a DropdownMenu, a row of
// a table and a file card.

import { icon } from "../icons";
import { DropdownMenuItem, DropdownMenuSeparator } from "@/components/ui/dropdown-menu";

export interface MenuItem {
  id: string;
  label: string;
  icon?: string | null;
  disabled?: boolean;
  destructive?: boolean;
  separator_after?: boolean;
}

export function MenuItems({ items, onPick }: { items: MenuItem[]; onPick: (id: string) => void }) {
  return items.map((item) => {
    const Icon = icon(item.icon);
    return (
      <div key={item.id} className="contents">
        <DropdownMenuItem disabled={Boolean(item.disabled)} variant={item.destructive ? "destructive" : "default"} onClick={() => onPick(item.id)}>
          {Icon ? <Icon /> : null}
          {item.label}
        </DropdownMenuItem>
        {item.separator_after ? <DropdownMenuSeparator /> : null}
      </div>
    );
  });
}
