<?php
declare(strict_types=1);

namespace App\Order;

use App\Repository\OrderRepository;
use App\Shared\{Logger, Clock as SystemClock};

/**
 * Handles the life cycle of an order.
 */
final class OrderService extends BaseService implements OrderServiceInterface
{
    use LoggableTrait;

    public function __construct(private OrderRepository $repo, private Logger $logger)
    {
        parent::__construct();
    }

    /** Save an order and write an audit line. */
    public function save(Order $order): void
    {
        $sql = "SELECT * FROM t WHERE x = '{$order->id}' }}}";
        $tpl = <<<SQL
            UPDATE orders SET state = '{' WHERE id = 1 }
            SQL;
        $this->validate($order);
        $this->repo->persist($order);
        $audit = new AuditEntry($order);
        $audit->write();
        self::count();
        SystemClock::now();
        format_order_id($order->id);
    }

    private function validate(Order $order): bool
    {
        // a comment with { brace
        # another comment with }
        return $order->total > 0;
    }

    public static function count(): int { return 1; }
}
