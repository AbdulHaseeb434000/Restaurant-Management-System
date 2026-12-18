"use client";

import { Lock, Pencil, Plus, Trash2 } from "lucide-react";
import { useEffect, useMemo, useState } from "react";
import { AsyncButton, Badge, ErrorBox, Field, Modal, PageHeader, Spinner, useConfirm, useToast } from "@/components/ui";
import { api } from "@/lib/api";
import { useApi } from "@/lib/hooks";
import type { PermissionInfo, RoleInfo } from "@/lib/types";

type NewRole = { key: string; name: string; description: string; copy_from: string };
type EditRole = { key: string; name: string; description: string };

const sameSet = (a: string[], b: string[]) => a.length === b.length && a.every((x) => b.includes(x));

export default function RolesPage() {
  const toast = useToast();
  const confirm = useConfirm();
  const { data: perms, error: permErr } = useApi<PermissionInfo[]>("/permissions");
  const { data: roles, error, reload } = useApi<RoleInfo[]>("/roles");
  // Unsaved ticks per role: role key -> permission list
  const [draft, setDraft] = useState<Record<string, string[]>>({});
  const [adding, setAdding] = useState<NewRole | null>(null);
  const [editing, setEditing] = useState<EditRole | null>(null);

  useEffect(() => setDraft({}), [roles]);

  const groups = useMemo(() => {
    const out: { group: string; items: PermissionInfo[] }[] = [];
    for (const p of perms ?? []) {
      const g = out.find((x) => x.group === p.group);
      if (g) g.items.push(p);
      else out.push({ group: p.group, items: [p] });
    }
    return out;
  }, [perms]);

  const current = (r: RoleInfo) => draft[r.key] ?? r.permissions;
  const dirty = (roles ?? []).filter((r) => draft[r.key] && !sameSet(draft[r.key], r.permissions));

  const toggle = (r: RoleInfo, key: string) => {
    const list = current(r);
    setDraft({ ...draft, [r.key]: list.includes(key) ? list.filter((k) => k !== key) : [...list, key] });
  };

  const saveAll = async () => {
    try {
      for (const r of dirty) await api.put(`/roles/${r.key}`, { permissions: draft[r.key] });
      toast(dirty.length === 1 ? `${dirty[0].name} updated` : `${dirty.length} roles updated`);
      reload();
    } catch (e) {
      toast((e as Error).message, "error");
    }
  };

  const addRole = async () => {
    if (!adding) return;
    try {
      await api.post("/roles", { key: adding.key.trim().toLowerCase(), name: adding.name, description: adding.description, copy_from: adding.copy_from || null });
      toast("Role added");
      setAdding(null);
      reload();
    } catch (e) {
      toast((e as Error).message, "error");
    }
  };

  const saveDetails = async () => {
    if (!editing) return;
    try {
      await api.put(`/roles/${editing.key}`, { name: editing.name, description: editing.description });
      toast("Role saved");
      setEditing(null);
      reload();
    } catch (e) {
      toast((e as Error).message, "error");
    }
  };

  const remove = async (r: RoleInfo) => {
    if (!(await confirm({ title: `Delete the ${r.name} role?`, message: "Only roles with no users can be deleted.", confirmText: "Delete", danger: true }))) return;
    try {
      await api.del(`/roles/${r.key}`);
      toast("Role deleted");
      reload();
    } catch (e) {
      toast((e as Error).message, "error");
    }
  };

  return (
    <div>
      <PageHeader
        title="Roles & Permissions"
        subtitle="Choose what each role can see and do. Changes apply on the user's next action."
        actions={
          <>
            {dirty.length > 0 && <button className="btn-secondary" onClick={() => setDraft({})}>Discard</button>}
            {dirty.length > 0 && <AsyncButton onClick={saveAll}>Save changes ({dirty.length})</AsyncButton>}
            <button className="btn-primary" onClick={() => setAdding({ key: "", name: "", description: "", copy_from: "" })}><Plus size={16} /> Add role</button>
          </>
        }
      />
      <ErrorBox message={error ?? permErr} />
      {!roles || !perms ? <Spinner /> : (
        <div className="card overflow-x-auto">
          <table className="table-base">
            <thead>
              <tr>
                <th className="min-w-[16rem]">Permission</th>
                {roles.map((r) => (
                  <th key={r.key} className="text-center align-top">
                    <div className="flex items-center justify-center gap-1">
                      {r.locked && <Lock size={12} />}
                      <span>{r.name}</span>
                    </div>
                    <div className="text-xs font-normal text-slate-400">{r.user_count} user{r.user_count === 1 ? "" : "s"}</div>
                    {!r.locked && (
                      <div className="mt-1 flex justify-center gap-1">
                        <button className="btn-ghost btn-sm" aria-label={`Edit ${r.name}`} onClick={() => setEditing({ key: r.key, name: r.name, description: r.description })}><Pencil size={12} /></button>
                        {!r.is_system && <button className="btn-ghost btn-sm text-red-600" aria-label={`Delete ${r.name}`} onClick={() => remove(r)}><Trash2 size={12} /></button>}
                      </div>
                    )}
                  </th>
                ))}
              </tr>
            </thead>
            <tbody>
              {groups.map((g) => (
                <GroupRows key={g.group} group={g.group} items={g.items} roles={roles} current={current} toggle={toggle} />
              ))}
            </tbody>
          </table>
        </div>
      )}
      <p className="mt-3 text-xs text-slate-500">
        Admin always has every permission. Managing users, roles and backups stays with admin only. AI agents act with the permissions of the person who asks or approves.
      </p>

      <Modal open={!!adding} onClose={() => setAdding(null)} title="Add role" footer={<AsyncButton onClick={addRole}>Add role</AsyncButton>}>
        {adding && (
          <div className="grid gap-3 sm:grid-cols-2">
            <Field label="Name"><input className="input" value={adding.name} onChange={(e) => setAdding({ ...adding, name: e.target.value })} placeholder="Supervisor" /></Field>
            <Field label="Key (lowercase, no spaces)"><input className="input" value={adding.key} onChange={(e) => setAdding({ ...adding, key: e.target.value.toLowerCase().replace(/[^a-z0-9_]/g, "_") })} placeholder="supervisor" /></Field>
            <Field label="Description" className="sm:col-span-2"><input className="input" value={adding.description} onChange={(e) => setAdding({ ...adding, description: e.target.value })} /></Field>
            <Field label="Start with permissions from" className="sm:col-span-2">
              <select className="input" value={adding.copy_from} onChange={(e) => setAdding({ ...adding, copy_from: e.target.value })}>
                <option value="">Nothing (tick them after)</option>
                {(roles ?? []).filter((r) => !r.locked).map((r) => <option key={r.key} value={r.key}>{r.name}</option>)}
              </select>
            </Field>
          </div>
        )}
      </Modal>

      <Modal open={!!editing} onClose={() => setEditing(null)} title="Edit role" footer={<AsyncButton onClick={saveDetails}>Save</AsyncButton>}>
        {editing && (
          <div className="grid gap-3">
            <Field label="Name"><input className="input" value={editing.name} onChange={(e) => setEditing({ ...editing, name: e.target.value })} /></Field>
            <Field label="Description"><input className="input" value={editing.description} onChange={(e) => setEditing({ ...editing, description: e.target.value })} /></Field>
          </div>
        )}
      </Modal>
    </div>
  );
}

function GroupRows({
  group,
  items,
  roles,
  current,
  toggle,
}: {
  group: string;
  items: PermissionInfo[];
  roles: RoleInfo[];
  current: (r: RoleInfo) => string[];
  toggle: (r: RoleInfo, key: string) => void;
}) {
  return (
    <>
      <tr>
        <td colSpan={roles.length + 1} className="bg-slate-50 text-xs font-semibold uppercase tracking-wide text-slate-500">{group}</td>
      </tr>
      {items.map((p) => (
        <tr key={p.key}>
          <td>
            <div className="font-medium">{p.label} {p.admin_only && <Badge color="purple">ADMIN ONLY</Badge>}</div>
            <div className="text-xs text-slate-500">{p.description}</div>
          </td>
          {roles.map((r) => {
            const fixed = r.locked || p.admin_only;
            return (
              <td key={r.key} className="text-center">
                <input
                  type="checkbox"
                  className="h-4 w-4 accent-brand-600"
                  aria-label={`${r.name}: ${p.label}`}
                  checked={r.locked || current(r).includes(p.key)}
                  disabled={fixed}
                  onChange={() => toggle(r, p.key)}
                />
              </td>
            );
          })}
        </tr>
      ))}
    </>
  );
}
