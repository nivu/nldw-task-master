-- 081_on_duty_client_location.sql
--
-- 001 FR-BOOK-14 / FR-BOOK-15: On Duty (an event, guest lecture or
-- conference on the company's behalf) and Client location (working at a
-- client's office). Both are working days, not leave, with no allowance:
-- the allowances table keeps its narrower check, so neither can be given
-- one. A reason is required, which bookings_reason_required (012) already
-- does for every category but wfh and compoff.

ALTER TABLE bookings DROP CONSTRAINT IF EXISTS bookings_category_check;
ALTER TABLE bookings ADD CONSTRAINT bookings_category_check
    CHECK (category IN (
        'wfh', 'casual', 'sick', 'compoff', 'additional', 'on_duty', 'client_location'
    ));
