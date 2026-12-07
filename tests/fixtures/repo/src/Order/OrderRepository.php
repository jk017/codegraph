<?php
namespace App\Repository;

class OrderRepository
{
    public function persist($order): void
    {
        $this->connection()->insert('orders', []);
    }

    private function connection() { return null; }
}
