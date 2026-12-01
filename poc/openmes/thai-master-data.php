<?php
// K Garden: Thai names for the OpenMES lists operators see (seed data, not translations, so lang/th.json does
// not reach them). Renames by the English seed name only, so a name a person already changed is left alone.
// Idempotent. Run:  tail -n +2 poc/openmes/thai-master-data.php | docker exec -i kgarden-openmes-backend php artisan tinker
$thai = [
    'line_statuses' => ['Todo' => 'รอทำ', 'In Progress' => 'กำลังทำ', 'Done' => 'เสร็จแล้ว'],
    'downtime_reasons' => [
        'Machine Breakdown' => 'เครื่องเสีย', 'Changeover / Setup' => 'เปลี่ยนงาน / ตั้งเครื่อง',
        'No Material Available' => 'วัตถุดิบไม่พอ', 'No Operator Available' => 'ไม่มีพนักงาน',
        'Quality Issue / Rework' => 'ปัญหาคุณภาพ / งานแก้', 'Planned Maintenance' => 'ซ่อมบำรุงตามแผน',
        'Scheduled Break' => 'พักตามเวลา', 'Cleaning / Sanitation' => 'ทำความสะอาด',
        'Waiting for Approval' => 'รออนุมัติ', 'Other' => 'อื่น ๆ',
    ],
    'scrap_reasons' => [
        'Dimension out of spec' => 'ขนาดไม่ได้สเปก', 'Surface defect' => 'ผิวงานเสีย', 'Wrong material' => 'ใช้วัตถุดิบผิด',
        'Machine malfunction' => 'เครื่องทำงานผิดปกติ', 'Operator error' => 'พนักงานทำผิดพลาด',
    ],
    'issue_types' => [
        'Material Defect' => 'วัตถุดิบมีตำหนิ', 'Material Shortage' => 'วัตถุดิบขาด',
        'Tool / Equipment Failure' => 'เครื่องมือ / อุปกรณ์เสีย', 'Quality Issue' => 'ปัญหาคุณภาพ',
        'Process Clarification Required' => 'ขั้นตอนไม่ชัดเจน ต้องสอบถาม', 'Safety Concern' => 'เรื่องความปลอดภัย',
        'Measurement / Dimension Error' => 'วัดขนาดผิด', 'Operator Assistance Required' => 'ต้องการคนช่วย',
        'Inbound Quality — Inspection Failed' => 'ตรวจรับวัตถุดิบไม่ผ่าน',
        'In-process Quality — Control Failed' => 'ตรวจระหว่างผลิตไม่ผ่าน', 'Other Issue' => 'ปัญหาอื่น ๆ',
    ],
];
foreach ($thai as $table => $names) {
    $n = 0;
    foreach ($names as $en => $th) {
        $n += DB::table($table)->where('name', $en)->update(['name' => $th, 'updated_at' => now()]);
    }
    echo "$table: $n renamed\n";
}
\Illuminate\Support\Facades\Cache::flush();
