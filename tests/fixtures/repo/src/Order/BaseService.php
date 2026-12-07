<?php
namespace App\Order;

abstract class BaseService
{
    public function __construct() {}
    protected function log(string $m): void { echo $m; }
}

interface OrderServiceInterface extends \Countable
{
    public function save(Order $order): void;
}

function format_order_id(int $id): string
{
    return sprintf('#%06d', $id);
}
