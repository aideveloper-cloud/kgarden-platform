<?php
// K Garden: lot numbers of produced goods LOT-YYYY-##### (yearly reset), the plant-wide default for every product
// (a product's own lot sequence would win). OpenMES' built-in lot sequences, so no code change. Idempotent.
// Run:  tail -n +2 poc/openmes/lot-numbering.php | docker exec -i kgarden-openmes-backend php artisan tinker
$seq = \App\Models\LotSequence::withoutGlobalScopes()->whereNull('product_type_id')->where('purpose', 'lot')->first();
$values = ['name' => 'K Garden lot', 'prefix' => 'LOT', 'pattern' => 'LOT-[year]-[seq]', 'pad_size' => 5,
           'reset_period' => 'yearly', 'year_prefix' => true, 'purpose' => 'lot'];
if ($seq) { $seq->update($values); echo "lot sequence updated\n"; }
else { $seq = \App\Models\LotSequence::create($values + ['product_type_id' => null, 'next_number' => 1]); echo "lot sequence created\n"; }
echo 'next lot: '.$seq->fresh()->previewNext()."\n";
