// K Garden: one-off import of production-pos (pos.kgarden.co.th) into OpenMES, 2026-12-18.
// Warehouses, raw materials, per-warehouse balances and the stock ledger as history.
// Re-runnable: rows are matched by code, history rows by source_type 'pos_import' + pos ledger id.
use App\Models\{Material, MaterialType, Warehouse, WarehouseStock, StockMovement};

$rows = array_map(fn ($l) => explode('|', $l), array_filter(file('/tmp/pos-20261218.txt', FILE_IGNORE_NEW_LINES), fn ($l) => $l !== '' && $l[0] !== '#'));
$typeId = MaterialType::where('code', 'raw_material')->value('id');
$out = [];

DB::transaction(function () use ($rows, $typeId, &$out) {
    $wh = [];
    foreach ($rows as $r) {
        if ($r[0] !== 'W') continue;
        $w = Warehouse::updateOrCreate(['code' => $r[1]], ['name' => $r[2], 'kind' => Warehouse::KIND_RAW_MATERIAL, 'erp_code' => $r[1], 'is_active' => true]);
        $wh[$r[1]] = $w->id;
        $wh[substr($r[1], 3)] = $w->id; // ledger rows use the code without "WH-"
    }
    $mat = [];
    $unit = [];
    foreach ($rows as $r) {
        if ($r[0] !== 'M') continue;
        $m = Material::withTrashed()->updateOrCreate(['code' => $r[1]], [
            'name' => $r[2],
            'description' => $r[3],
            'material_type_id' => $typeId,
            'unit_of_measure' => $r[4],
            'external_code' => $r[1],
            'external_system' => 'production-pos',
            'is_active' => true,
            'extra_data' => array_filter(['pos_group' => $r[3], 'spoolman' => $r[5] === '1', 'standard_weight_kg' => $r[6] === '' ? null : (float) $r[6]], fn ($v) => $v !== null),
        ]);
        if ($m->trashed()) $m->restore();
        $mat[$r[1]] = $m->id;
        $unit[$r[1]] = $r[4];
    }
    $total = [];
    foreach ($rows as $r) {
        if ($r[0] !== 'B') continue;
        WarehouseStock::updateOrCreate(
            ['warehouse_id' => $wh[$r[1]], 'material_id' => $mat[$r[2]], 'material_lot_id' => null, 'product_type_id' => null],
            ['quantity' => (float) $r[3], 'unit_of_measure' => $unit[$r[2]]],
        );
        $total[$r[2]] = ($total[$r[2]] ?? 0) + (float) $r[3];
    }
    foreach ($total as $code => $q) {
        Material::whereKey($mat[$code])->update(['stock_quantity' => $q, 'last_stock_sync_at' => now()]);
    }
    $refs = ['c' => 'ตัดจากพื้นสต็อก', 'r' => 'รับเข้าพื้นสต็อก', 'product_create' => 'ยอดตอนสร้างสินค้า', 'stock_rm_opening' => 'ยอดยกมา'];
    StockMovement::where('source_type', 'pos_import')->delete();
    $n = 0;
    foreach ($rows as $r) {
        if ($r[0] !== 'L') continue;
        [, $id, $at, $kind, $ref, $sku, $w, $lot, $qty, $after, $kg, $op] = $r;
        $note = 'pos #' . $id . ' · ' . ($refs[$ref] ?? $ref);
        if ($lot !== '') $note .= ' · ' . $lot;
        if ($kg !== '') $note .= ' · ' . rtrim(rtrim(number_format((float) $kg, 2, '.', ''), '0'), '.') . ' กก.';
        if ($op !== '') $note .= ' · ' . $op;
        StockMovement::create([
            'material_id' => $mat[$sku],
            'warehouse_id' => $wh[$w],
            'movement_type' => $kind === 'R' ? StockMovement::TYPE_RECEIPT : StockMovement::TYPE_CONSUME,
            'quantity' => (float) $qty,
            'balance_after' => (float) $after,
            'source_type' => 'pos_import',
            'source_id' => (int) $id,
            'reason' => $note,
            'performed_at' => \Carbon\Carbon::parse($at . 'Z')->setTimezone(config('app.timezone')),
        ]);
        $n++;
    }
    $out = ['warehouses' => count(array_unique($wh)), 'materials' => count($mat), 'balances' => WarehouseStock::whereIn('material_id', $mat)->count(), 'stock_total' => array_sum($total), 'movements' => $n];
});
echo json_encode($out), "\n";
